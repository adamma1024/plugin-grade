"""Write bench.toml from the structure tomllib reads, so the web app can edit and save it.

Covers what bench.toml uses: tables, arrays of tables, and inline tables for small scalar-only
tables inside array entries (e.g. `grep = { file = "*.md", re = "x" }` in [[cases.checks]]).
"""
from __future__ import annotations

import json
import math
import re

BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _str(v: str) -> str:
    try:
        v.encode("utf-8")
    except UnicodeEncodeError as e:  # regression: a lone surrogate crashed the write instead of a clear error
        raise ValueError(f"text {v[:40]!r} is not valid Unicode") from e
    # json.dumps escapes all control characters TOML forbids except DEL (U+007F).
    return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")


def _key(k: str) -> str:
    return k if BARE.match(k) else _str(k)


def _scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            raise ValueError("bench.toml numbers must be finite")
        s = repr(v)
        return s if any(c in s for c in ".eE") else s + ".0"
    if isinstance(v, str):
        return _str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_scalar(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(k)} = {_scalar(x)}" for k, x in v.items() if x is not None) + " }"
    raise ValueError(f"cannot write {type(v).__name__} to bench.toml")


def _is_table_list(v) -> bool:
    return isinstance(v, list) and bool(v) and all(isinstance(x, dict) for x in v)


def _flat(d: dict) -> bool:
    return all(not isinstance(v, dict) and not _is_table_list(v) for v in d.values())


def _emit(prefix: str, d: dict, out: list[str], in_array: bool) -> None:
    # regression: browsers put number-like keys ("1".."5" rubric anchors) first; keep them after id and ask.
    d = {**{k: v for k, v in d.items() if not k.isdigit()}, **{k: v for k, v in d.items() if k.isdigit()}}
    for k, v in d.items():
        if v is None or (isinstance(v, dict) and not (in_array and _flat(v))) or _is_table_list(v):
            continue
        out.append(f"{_key(k)} = {_scalar(v)}")
    for k, v in d.items():
        if isinstance(v, dict) and not (in_array and _flat(v)):
            name = f"{prefix}.{_key(k)}" if prefix else _key(k)
            out += ["", f"[{name}]"]
            _emit(name, v, out, False)
    for k, v in d.items():
        if _is_table_list(v):
            name = f"{prefix}.{_key(k)}" if prefix else _key(k)
            for item in v:
                out += ["", f"[[{name}]]"]
                _emit(name, item, out, True)


def dumps(data: dict) -> str:
    out: list[str] = []
    _emit("", data, out, False)
    return "\n".join(out).strip() + "\n"
