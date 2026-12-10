"""Deterministic checks, run in the trial workspace after Codex finishes."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .bench import Check


def _files(ws: Path, pattern: str) -> list[Path]:
    return sorted(p for p in ws.glob(pattern) if p.is_file() and ".git" not in p.relative_to(ws).parts)


def run_check(check: Check, ws: Path, final_message: str, timeout: int = 300) -> dict:
    out = {"check": check.label(), "kind": check.kind, "passed": False, "detail": ""}
    try:
        if check.kind == "run":
            env = {k: v for k, v in os.environ.items() if not k.startswith("CODEX_")}
            r = subprocess.run(check.spec, shell=True, cwd=ws, env=env, capture_output=True, text=True, timeout=timeout)
            out["passed"] = r.returncode == 0
            out["detail"] = f"exit {r.returncode}\n" + (r.stdout + r.stderr)[-1500:]
        elif check.kind in ("grep", "not_grep"):
            rx = re.compile(check.spec["re"], re.M)
            files = _files(ws, check.spec["file"])
            hits = [str(f.relative_to(ws)) for f in files if rx.search(f.read_text(errors="replace"))]
            if check.kind == "grep":
                out["passed"] = bool(hits)
                out["detail"] = f"matched in {hits}" if hits else f"no match in {len(files)} file(s) for {check.spec['file']}"
            else:
                out["passed"] = not hits
                out["detail"] = f"forbidden match in {hits}" if hits else "no forbidden match"
        elif check.kind == "file_exists":
            files = _files(ws, check.spec)
            out["passed"] = bool(files)
            out["detail"] = f"found {[str(f.relative_to(ws)) for f in files][:5]}" if files else "missing"
        elif check.kind == "output_contains":
            out["passed"] = check.spec.lower() in final_message.lower()
            out["detail"] = "found in final message" if out["passed"] else "not in final message"
        elif check.kind == "output_regex":
            out["passed"] = re.search(check.spec, final_message, re.M) is not None
            out["detail"] = "matched final message" if out["passed"] else "no match in final message"
    except subprocess.TimeoutExpired:
        out["detail"] = f"timed out after {timeout}s"
    except re.error as e:
        out["detail"] = f"bad regex: {e}"
    except OSError as e:
        out["detail"] = f"error: {e}"
    return out


def run_all(checks: list[Check], ws: Path, final_message: str) -> list[dict]:
    return [run_check(c, ws, final_message) for c in checks]
