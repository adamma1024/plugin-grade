"""Deterministic checks, run in the trial workspace after Codex finishes."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .bench import Check


# Agent-written code runs in `run` checks (npm test, pytest, make). It gets no network, a throwaway
# HOME, a scrubbed environment, and on macOS no read access to these credential folders.
SECRET_DIRS = (".codex", ".ssh", ".aws", ".config/gh", ".gnupg", ".docker", ".kube", ".netrc", ".npmrc",
               ".pypirc", ".git-credentials", "Library/Keychains")
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "SHELL", "USER", "LOGNAME")


class BadPattern(ValueError):
    pass


def _files(ws: Path, pattern: str) -> list[Path]:
    if not pattern or Path(pattern).is_absolute() or ".." in Path(pattern).parts:
        raise BadPattern(f"pattern {pattern!r} must be a relative path inside the workspace")
    root = ws.resolve()
    out = []
    for p in ws.glob(pattern):
        try:
            rel = p.resolve().relative_to(root)
        except ValueError:
            continue  # a symlink pointing outside the workspace
        if p.is_file() and ".git" not in rel.parts:
            out.append(p)
    return sorted(out)


def sandbox_profile(real_home: Path) -> str:
    rules = ["(version 1)", "(allow default)", "(deny network-outbound (remote ip))"]
    for d in SECRET_DIRS:
        target = real_home / d
        rules.append(f'(deny file-read* (subpath "{target}"))')
    return "".join(rules)


def check_command(spec: str, fake_home: Path) -> tuple[list[str], dict]:
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env.update(HOME=str(fake_home), TMPDIR=str(fake_home / "tmp"), CI="1", NO_COLOR="1")
    cmd = ["/bin/sh", "-c", spec]
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        cmd = ["sandbox-exec", "-p", sandbox_profile(Path.home()), *cmd]
    return cmd, env


def run_check(check: Check, ws: Path, final_message: str, timeout: int = 300) -> dict:
    out = {"check": check.label(), "kind": check.kind, "passed": False, "detail": ""}
    try:
        if check.kind == "run":
            with tempfile.TemporaryDirectory(prefix="pgrade-check-") as fake:
                (Path(fake) / "tmp").mkdir()
                cmd, env = check_command(check.spec, Path(fake))
                r = subprocess.run(cmd, cwd=ws, env=env, capture_output=True, text=True, timeout=timeout)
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
        out["config_error"] = True
    except BadPattern as e:
        out["detail"] = str(e)
        out["config_error"] = True
    except OSError as e:
        out["detail"] = f"error: {e}"
    return out


def run_all(checks: list[Check], ws: Path, final_message: str) -> list[dict]:
    return [run_check(c, ws, final_message) for c in checks]
