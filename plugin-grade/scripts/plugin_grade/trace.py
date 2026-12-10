"""Turn a `codex exec --json` event stream into facts we can score."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .codexenv import MARKET

FOREIGN = re.compile(r"/plugins/cache/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)/")
CACHE = f"plugins/cache/{MARKET}"


def skill_reads(cmd: str, names) -> list[str]:
    """Plugins whose SKILL.md this command reads, in the order they appear in it.

    A pick is opening a skill's instructions: `<plugin>/<version>/skills/<skill>/SKILL.md` under the
    private marketplace cache (absolute, or relative after `cd` into the cache). Listing or searching
    a plugin folder is not a pick.
    """
    if CACHE not in cmd:
        return []
    alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    if not alt:
        return []
    rx = re.compile(r"(?:^|[\s/'\"=])(" + alt + r")/[^/\s'\"]+/skills/[^\s'\"]*SKILL\.md")
    hits = [(m.start(), m.group(1)) for m in rx.finditer(cmd)]
    # `cd .../pgrade/<plugin>[/<version>] && cat skills/x/SKILL.md`
    cd = re.compile(r"\bcd\s+['\"]?[^\s'\";&|]*" + re.escape(CACHE) + r"/(" + alt + r")(?:/[^\s'\";&|]*)?['\"]?\s*(?:&&|;)")
    for m in cd.finditer(cmd):
        if re.search(r"(?:^|[\s/'\"])skills/[^\s'\"]*SKILL\.md", cmd[m.end():]):
            hits.append((m.start(), m.group(1)))
    out = []
    for _, name in sorted(hits):
        if name not in out:
            out.append(name)
    return out


@dataclass
class Trace:
    messages: list[str] = field(default_factory=list)
    commands: list[dict] = field(default_factory=list)
    mcp_calls: list[dict] = field(default_factory=list)
    picks: list[str] = field(default_factory=list)  # plugin names in order of first use
    usage: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    breaches: list[str] = field(default_factory=list)  # MCP servers outside the plugins under test
    foreign: list[str] = field(default_factory=list)   # plugin@marketplace read but not under test
    rejected_approvals: int = 0
    events: int = 0

    @property
    def final_message(self) -> str:
        return self.messages[-1] if self.messages else ""

    @property
    def tokens(self) -> int:
        return int(self.usage.get("input_tokens", 0)) + int(self.usage.get("output_tokens", 0))


# Built-in tools Codex reports under server "codex" (regression: counted as a foreign server, which stopped runs).
CODEX_RESOURCE_TOOLS = {"list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"}


def parse(lines, plugins: dict[str, dict]) -> Trace:
    """plugins: name -> {"skills": [...], "mcp": [...]} for every installed plugin."""
    t = Trace()
    mcp_owner = {srv: name for name, info in plugins.items() for srv in info.get("mcp", [])}

    def scan_foreign(text):
        for mkt, name in FOREIGN.findall(text):
            ref = f"{name}@{mkt}"
            if mkt != MARKET and ref not in t.foreign:
                t.foreign.append(ref)

    def pick(name):
        if name not in t.picks:
            t.picks.append(name)

    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        t.events += 1
        typ = ev.get("type", "")
        if typ == "turn.completed":
            for k, v in (ev.get("usage") or {}).items():
                if isinstance(v, (int, float)):
                    t.usage[k] = t.usage.get(k, 0) + v
            continue
        if typ in ("turn.failed", "error"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") or json.dumps(ev)[:300]
            t.errors.append(str(msg))
            continue
        item = ev.get("item") or {}
        if typ != "item.completed":
            continue
        kind = item.get("type")
        if kind == "agent_message":
            t.messages.append(item.get("text", ""))
        elif kind == "command_execution":
            cmd = item.get("command", "")
            t.commands.append({"command": cmd, "exit_code": item.get("exit_code"),
                               "output": (item.get("aggregated_output") or "")[-800:]})
            for name in skill_reads(cmd, plugins):
                pick(name)
            scan_foreign(cmd)
            if "approval request failed" in (item.get("aggregated_output") or "") or item.get("status") == "declined":
                t.rejected_approvals += 1
        elif kind == "mcp_tool_call":
            srv = item.get("server", "")
            tool = item.get("tool")
            t.mcp_calls.append({"server": srv, "tool": tool, "error": item.get("error")})
            if srv == "codex" and tool in CODEX_RESOURCE_TOOLS:
                # Codex's own resource tools; they only reach a server when they name one.
                args = item.get("arguments")
                if isinstance(args, dict):  # anything else stays a breach on "codex" (fail closed)
                    target = args.get("server")
                    if target in (None, ""):
                        continue
                    srv = str(target)
            if srv in mcp_owner:
                pick(mcp_owner[srv])
            else:
                t.breaches.append(srv)
        elif kind == "file_change" or kind == "reasoning" or kind == "todo_list":
            continue
        elif kind == "error":
            t.errors.append(item.get("message", "error item"))
        else:
            for name in skill_reads(json.dumps(item), plugins):
                pick(name)
    return t


def parse_file(path: Path, plugins: dict[str, dict]) -> Trace:
    with open(path, errors="replace") as f:
        return parse(f, plugins)


def mentions(text: str, candidates: dict[str, list[str]]) -> list[str]:
    """Names from `candidates` (name -> aliases) mentioned in text, in order of first mention."""
    found = []
    low = text.lower()
    for name, aliases in candidates.items():
        pos = []
        for a in aliases:
            m = re.search(r"(?<![\w-])" + re.escape(a.lower()) + r"(?![\w-])", low)
            if m:
                pos.append(m.start())
        if pos:
            found.append((min(pos), name))
    return [n for _, n in sorted(found)]
