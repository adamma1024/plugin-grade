"""Run Codex in a sealed environment.

Each arm of a run gets its own HOME and CODEX_HOME. Only the plugins under test
are installed there, from a private local marketplace named `pgrade`. Account
connectors, cloud plugins, bundled skills, browser and computer use are turned
off, so the model cannot touch real accounts and the only plugins it can choose
are the ones we installed. Verified on codex-cli 0.174: without `--disable apps`
a trial called the account's Sites connector and created a real site.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .bench import ModelSpec
from .plugin import Plugin

MARKET = "pgrade"

# Feature flags that reach outside the sandbox or add rival plugins/skills.
ISOLATION_DISABLE = (
    "apps", "remote_plugin", "browser_use", "browser_use_external", "computer_use",
    "image_generation", "in_app_browser", "multi_agent", "goals", "tool_suggest", "memories",
)
# Account catalog plugins that Codex 0.174 downloads into plugins/cache during the first exec,
# even with remote_plugin disabled. Later sessions in that home are then offered their skills
# (sites, pages, google-drive, ...), which compete with the plugins under test. No config key
# turns the sync off, so the folder is created read-only before any exec and the sync fails.
BLOCKED_CACHES = ("openai-curated-remote",)
# These must be switchable, or the run is refused: they are the ones that leak.
REQUIRED_DISABLE = ("apps", "remote_plugin")

CANDIDATE_BINARIES = (
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
    "/Applications/Codex.app/Contents/Resources/codex",
)


class CodexError(RuntimeError):
    pass


def find_codex() -> str:
    env = os.environ.get("PGRADE_CODEX")
    if env:
        if not os.access(env, os.X_OK):
            raise CodexError(f"PGRADE_CODEX={env} is not an executable file")
        return env
    on_path = shutil.which("codex")
    if on_path:
        return on_path
    for cand in CANDIDATE_BINARIES:
        if os.access(cand, os.X_OK):
            return cand
    raise CodexError("Codex CLI not found. Install it, put `codex` on PATH, or set PGRADE_CODEX to its path.")


def user_codex_home() -> Path:
    return Path(os.environ.get("PGRADE_USER_CODEX_HOME", Path.home() / ".codex"))


def feature_names(codex: str) -> set[str]:
    try:
        out = subprocess.run([codex, "features", "list"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CodexError(f"could not run `codex features list`: {e}") from e
    names = {line.split()[0] for line in out.splitlines() if line.strip()}
    if not names:
        raise CodexError(f"`{codex} features list` printed nothing, so isolation cannot be checked; refusing to run. "
                         "Update Codex, or check that this binary is the Codex CLI.")
    return names


def isolation_flags(features: set[str], web_search: bool = False) -> list[str]:
    missing = [f for f in REQUIRED_DISABLE if f not in features]
    if missing and features:
        raise CodexError(
            f"this Codex build has no feature flag {missing}; plugin-grade cannot seal trials from account "
            "connectors, so it refuses to run. Update plugin-grade's ISOLATION_DISABLE for this version.")
    flags: list[str] = []
    for f in ISOLATION_DISABLE:
        if not features or f in features:
            flags += ["--disable", f]
    flags += ["-c", "skills.bundled.enabled=false", "-c", 'approval_policy="never"']
    flags += ["-c", 'web_search="live"' if web_search else 'web_search="disabled"']
    return flags


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{json.dumps(k)} = {_toml_value(x)}" for k, x in v.items()) + " }"
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v))


def _last_refresh(text: str) -> datetime | None:
    try:
        raw = json.loads(text).get("last_refresh")
        return datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None
    except (ValueError, AttributeError):
        return None


PASS_ENV = ("PATH", "LANG", "TERM", "SHELL", "USER", "LOGNAME", "TMPDIR", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR",
            "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "CODEX_API_KEY",
            "OPENAI_API_KEY", "OPENAI_BASE_URL")


_LIVE: set = set()
_LIVE_LOCK = threading.Lock()
_STOPPING = threading.Event()


def allow_new_sessions() -> None:
    _STOPPING.clear()


def kill_all(stopping: bool = True) -> int:
    """Stop every Codex session still running (each runs in its own process group) and, by default,
    refuse to start new ones until allow_new_sessions(). Returns how many were stopped."""
    with _LIVE_LOCK:
        if stopping:
            _STOPPING.set()
        procs = list(_LIVE)
    for proc in procs:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    return len(procs)


def redact(text: str, secrets) -> str:
    """Replace every known secret value in text."""
    for s in sorted({x for x in secrets if x and len(x) >= 8}, key=len, reverse=True):
        text = text.replace(s, "[redacted]")
    return text


class AuthBridge:
    """Hands the user's Codex login to sealed homes and brings refreshed tokens back.

    ChatGPT logins rotate refresh tokens. If a trial refreshes, the copy holds the
    only valid token, so it is written back to the user's auth.json (only when that
    file has not changed since we copied it). Copies are deleted afterwards.
    """

    def __init__(self, source_home: Path | None = None):
        self.source = (source_home or user_codex_home()) / "auth.json"
        self.api_key = bool(os.environ.get("CODEX_API_KEY"))
        self.snapshot: str | None = None
        self.best: str | None = None       # newest refreshed login seen in any copy
        self.copies: list[Path] = []
        self.lock = threading.Lock()

    def secrets(self) -> list[str]:
        """Token values that must never be written into run outputs."""
        found = [os.environ.get(k, "") for k in ("CODEX_API_KEY", "OPENAI_API_KEY")]
        texts = [self.snapshot, self.best]
        try:
            texts.append(self.source.read_text())
        except OSError:
            pass

        def walk(v):
            if isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, str) and len(v) >= 16:
                found.append(v)

        for t in texts:
            if t:
                try:
                    data = json.loads(t)
                except ValueError:
                    continue
                walk(data.get("tokens"))
                walk({"k": data.get("OPENAI_API_KEY")})
        return sorted({f for f in found if f})

    def preflight(self) -> list[str]:
        if self.api_key:
            return []
        if not self.source.is_file():
            raise CodexError(f"no Codex login at {self.source}. Run `codex login`, or set CODEX_API_KEY.")
        notes = []
        lr = _last_refresh(self.source.read_text())
        if lr and (datetime.now(timezone.utc) - lr).days >= 6:
            notes.append(f"Codex login last refreshed {lr:%Y-%m-%d}. Open Codex once before a long run so "
                         "the token is fresh; plugin-grade will copy back any refresh that happens mid-run.")
        return notes

    def give(self, codex_home: Path) -> None:
        """Write the newest login we know into a sealed home (refresh tokens rotate)."""
        if self.api_key:
            return
        with self.lock:
            if self.snapshot is None:
                self.snapshot = self.source.read_text()
            text = self.best or self.snapshot
            dest = codex_home / "auth.json"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text)
            os.chmod(dest, 0o600)
            if dest not in self.copies:
                self.copies.append(dest)

    def _consider(self, text: str) -> None:
        lr = _last_refresh(text)
        cur = _last_refresh(self.best or self.snapshot or "")
        if text != self.snapshot and lr and (cur is None or lr > cur):
            self.best = text

    def sync_one(self, copy: Path) -> None:
        """Remember a refreshed login from a copy that is about to be deleted."""
        with self.lock:
            if copy.is_file():
                self._consider(copy.read_text())
            try:
                copy.unlink()
            except FileNotFoundError:
                pass
            if copy in self.copies:
                self.copies.remove(copy)

    def sync_back(self) -> list[str]:
        notes = []
        if self.api_key or self.snapshot is None:
            return notes
        with self.lock:
            for c in self.copies:
                if c.is_file():
                    self._consider(c.read_text())
        best = self.best
        if best is not None:
            current = self.source.read_text() if self.source.is_file() else ""
            if current == self.snapshot:
                tmp = self.source.with_suffix(".json.pgrade-tmp")
                tmp.write_text(best)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.source)
                notes.append("Codex refreshed its login during the run; the new token was saved to your auth.json.")
            else:
                notes.append("Codex refreshed its login during the run, but your auth.json also changed; kept yours. "
                             "If Codex asks you to log in again, run `codex login`.")
        for c in self.copies:
            try:
                c.unlink()
            except FileNotFoundError:
                pass
        self.copies.clear()
        return notes


@dataclass
class ExecResult:
    exit_code: int | None
    timed_out: bool
    seconds: float
    stderr_tail: str
    stopped: bool = False  # never started because the run was stopping


class Home:
    """A sealed HOME + CODEX_HOME with a fixed set of plugins installed."""

    def __init__(self, root: Path, codex: str, plugins: list[Plugin], providers: dict, auth: AuthBridge):
        self.root = root
        self.codex = codex
        self.plugins = plugins
        self.providers = providers
        self.auth = auth
        self.home = root / "home"
        self.codex_home = self.home / ".codex"
        self.market = root / "market"

    def env(self) -> dict:
        # Only what Codex needs: no cloud keys or tokens from the user's shell reach the session.
        keep = set(PASS_ENV) | {p.get("env_key") for p in self.providers.values() if isinstance(p, dict)}
        env = {k: v for k, v in os.environ.items() if k in keep or k.startswith("LC_")}
        env["HOME"] = str(self.home)
        env["CODEX_HOME"] = str(self.codex_home)
        return env

    def setup(self, base_flags: list[str]) -> None:
        self.codex_home.mkdir(parents=True, exist_ok=True)
        self.auth.give(self.codex_home)
        lines = []
        if self.plugins:
            entries = []
            for p in self.plugins:
                dest = self.market / "plugins" / p.name
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(p.root, dest, ignore=shutil.ignore_patterns(".git", ".plugin-grade"))
                entries.append({"name": p.name, "source": {"source": "local", "path": f"./plugins/{p.name}"},
                                "policy": {"installation": "AVAILABLE", "authentication": "ON_USE"},
                                "category": "Developer Tools"})
            mj = self.market / ".agents" / "plugins" / "marketplace.json"
            mj.parent.mkdir(parents=True, exist_ok=True)
            mj.write_text(json.dumps({"name": MARKET, "plugins": entries}, indent=2))
            lines += [f"[marketplaces.{MARKET}]", 'source_type = "local"', f"source = {json.dumps(str(self.market))}", ""]
        for name, conf in self.providers.items():
            lines.append(f"[model_providers.{name}]")
            lines += [f"{k} = {_toml_value(v)}" for k, v in conf.items()]
            lines.append("")
        (self.codex_home / "config.toml").write_text("\n".join(lines))
        for p in self.plugins:
            r = subprocess.run([self.codex, "plugin", "add", f"{p.name}@{MARKET}", *base_flags],
                               env=self.env(), capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                raise CodexError(f"installing {p.name} into the sealed home failed: {r.stderr.strip()[-500:]}")
        cache = self.codex_home / "plugins" / "cache"
        for name in BLOCKED_CACHES:
            d = cache / name
            if d.exists():
                shutil.rmtree(d)
            d.mkdir(parents=True)
            os.chmod(d, 0o555)

    def clone(self, root: Path) -> "Home":
        """A private copy for one trial, so no session sees state left by another.

        Take clones before any exec runs in this home: it is the pristine template.
        """
        h = Home(root, self.codex, self.plugins, self.providers, self.auth)
        shutil.copytree(self.home, h.home, symlinks=True, ignore=shutil.ignore_patterns("auth.json"))
        self.auth.give(h.codex_home)
        return h

    def discard(self) -> None:
        for d in (self.codex_home / "plugins" / "cache" / n for n in BLOCKED_CACHES):
            if d.exists():
                os.chmod(d, 0o755)
        auth = self.codex_home / "auth.json"
        if auth.exists() and not self.auth.api_key:
            self.auth.sync_one(auth)
        shutil.rmtree(self.root, ignore_errors=True)

    def exec(self, model: ModelSpec, prompt: str, cwd: Path, sandbox: str, flags: list[str], out: Path,
             timeout: int, network: bool = False, output_schema: Path | None = None,
             last_message: Path | None = None) -> ExecResult:
        args = [self.codex, "exec", "--json", "--ephemeral", "--skip-git-repo-check",
                "-C", str(cwd), "-s", sandbox, "-m", model.model, *flags]
        if model.effort:
            args += ["-c", f'model_reasoning_effort="{model.effort}"']
        if model.provider:
            args += ["-c", f'model_provider="{model.provider}"']
        if network and sandbox == "workspace-write":
            args += ["-c", "sandbox_workspace_write.network_access=true"]
        if output_schema:
            args += ["--output-schema", str(output_schema)]
        if last_message:
            args += ["-o", str(last_message)]
        args.append("-")  # prompt on stdin, so a prompt starting with '-' is safe
        out.parent.mkdir(parents=True, exist_ok=True)
        err_path = out.with_suffix(".stderr")
        start = time.monotonic()
        with open(out, "wb") as fo, open(err_path, "wb") as fe:
            with _LIVE_LOCK:  # checked under the lock kill_all takes, so no session starts after a stop
                if _STOPPING.is_set():
                    return ExecResult(-1, False, 0.0, "not started: the run is stopping", stopped=True)
                proc = subprocess.Popen(args, cwd=cwd, env=self.env(), stdin=subprocess.PIPE, stdout=fo, stderr=fe,
                                        start_new_session=True)
                _LIVE.add(proc)
            try:
                proc.stdin.write(prompt.encode())
                proc.stdin.close()
            except BrokenPipeError:
                pass
            timed_out = False
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=10)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
            finally:
                with _LIVE_LOCK:
                    _LIVE.discard(proc)
        tail = err_path.read_text(errors="replace")[-1500:] if err_path.exists() else ""
        return ExecResult(proc.returncode, timed_out, time.monotonic() - start, tail)
