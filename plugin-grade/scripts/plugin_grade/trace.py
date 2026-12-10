"""Turn a `codex exec --json` event stream into facts we can score."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .codexenv import MARKET

FOREIGN = re.compile(r"/plugins/cache/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)/")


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


def parse(lines, plugins: dict[str, dict]) -> Trace:
    """plugins: name -> {"skills": [...], "mcp": [...]} for every installed plugin."""
    t = Trace()
    paths = {name: f"/plugins/cache/{MARKET}/{name}/" for name in plugins}
    mcp_owner = {srv: name for name, info in plugins.items() for srv in info.get("mcp", [])}
    skill_re = {name: re.compile(r"\b" + re.escape(name) + r":(" + "|".join(map(re.escape, info.get("skills", []))) + r")\b")
                for name, info in plugins.items() if info.get("skills")}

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
            text = item.get("text", "")
            t.messages.append(text)
            for name, rx in skill_re.items():
                if rx.search(text):
                    pick(name)
        elif kind == "command_execution":
            cmd = item.get("command", "")
            t.commands.append({"command": cmd, "exit_code": item.get("exit_code"),
                               "output": (item.get("aggregated_output") or "")[-800:]})
            for name, frag in paths.items():
                if frag in cmd:
                    pick(name)
            scan_foreign(cmd)
            if "approval request failed" in (item.get("aggregated_output") or "") or item.get("status") == "declined":
                t.rejected_approvals += 1
        elif kind == "mcp_tool_call":
            srv = item.get("server", "")
            t.mcp_calls.append({"server": srv, "tool": item.get("tool"), "error": item.get("error")})
            if srv in mcp_owner:
                pick(mcp_owner[srv])
            else:
                t.breaches.append(srv)
        elif kind == "file_change" or kind == "reasoning" or kind == "todo_list":
            continue
        elif kind == "error":
            t.errors.append(item.get("message", "error item"))
        else:
            blob = json.dumps(item)
            for name, frag in paths.items():
                if frag in blob:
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
