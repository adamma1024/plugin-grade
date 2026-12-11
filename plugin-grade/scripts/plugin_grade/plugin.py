"""Read a Codex plugin from disk: manifest, skills, MCP servers."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class PluginError(ValueError):
    pass


@dataclass
class Skill:
    name: str
    description: str
    path: Path
    tokens: int  # rough: bytes / 4


@dataclass
class Plugin:
    root: Path
    name: str
    version: str
    description: str
    display_name: str
    skills: list[Skill] = field(default_factory=list)
    mcp_servers: list[str] = field(default_factory=list)
    manifest_path: Path | None = None

    @property
    def aliases(self) -> list[str]:
        out = {self.name}
        if self.display_name:
            out.add(self.display_name)
        return sorted(out, key=len, reverse=True)

    def content_hash(self) -> str:
        h = hashlib.sha256()
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root).parts
            if p.is_file() and not {".git", ".plugin-grade", "node_modules"} & set(rel):
                h.update(str(p.relative_to(self.root)).encode())
                h.update(p.read_bytes())
        return h.hexdigest()[:12]


def _frontmatter(text: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    out = {}
    if not m:
        return out
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load(root: str | Path) -> Plugin:
    root = Path(root).resolve()
    manifest = None
    for cand in (root / ".codex-plugin" / "plugin.json", root / "plugin.json"):
        if cand.is_file():
            manifest = cand
            break
    if manifest is None:
        raise PluginError(f"{root}: no .codex-plugin/plugin.json or plugin.json; is this a Codex plugin folder?")
    try:
        data = json.loads(manifest.read_text())
    except json.JSONDecodeError as e:
        raise PluginError(f"{manifest}: not valid JSON ({e})") from e
    name = data.get("name")
    if not isinstance(name, str) or not name:
        raise PluginError(f"{manifest}: missing \"name\"")
    iface = data.get("interface") or {}
    plugin = Plugin(
        root=root,
        name=name,
        version=str(data.get("version", "0.0.0")),
        description=str(data.get("description", "")),
        display_name=str(iface.get("displayName", "")),
        manifest_path=manifest,
    )
    skills_rel = data.get("skills", "./skills/")
    skills_dir = (root / skills_rel).resolve() if isinstance(skills_rel, str) else root / "skills"
    if skills_dir.is_dir():
        for md in sorted(skills_dir.glob("*/SKILL.md")):
            text = md.read_text(errors="replace")
            fm = _frontmatter(text)
            plugin.skills.append(Skill(fm.get("name", md.parent.name), fm.get("description", ""), md, len(text.encode()) // 4))
    mcp = data.get("mcpServers")
    mcp_file = None
    if isinstance(mcp, str):
        mcp_file = (root / mcp).resolve()
    elif isinstance(mcp, dict):
        plugin.mcp_servers = sorted(mcp.get("mcpServers", mcp).keys())
    elif (root / ".mcp.json").is_file():
        mcp_file = root / ".mcp.json"
    if mcp_file and mcp_file.is_file():
        try:
            m = json.loads(mcp_file.read_text())
            plugin.mcp_servers = sorted((m.get("mcpServers") or m).keys())
        except (json.JSONDecodeError, AttributeError):
            pass
    return plugin


def resolve_ref(ref: str, base: Path, codex_home: Path | None = None) -> Path:
    """A competitor is a folder path, or `name@marketplace` from the user's Codex.

    `name@marketplace` is looked up in the user's plugin cache first, then in a
    local marketplace source listed in their config.toml.
    """
    p = (base / ref).expanduser()
    if p.is_dir():
        return p.resolve()
    if "@" not in ref:
        raise PluginError(f"competitor '{ref}': not a folder, and not in name@marketplace form")
    name, mkt = ref.split("@", 1)
    home = codex_home or Path(os.environ.get("PGRADE_USER_CODEX_HOME", Path.home() / ".codex"))
    cache = home / "plugins" / "cache" / mkt / name
    if cache.is_dir():
        versions = sorted((d for d in cache.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)
        if versions:
            return versions[0]
    cfg = home / "config.toml"
    if cfg.is_file():
        try:
            conf = tomllib.loads(cfg.read_text())
        except tomllib.TOMLDecodeError:
            conf = {}
        src = (conf.get("marketplaces", {}).get(mkt) or {})
        if src.get("source_type") == "local" and src.get("source"):
            mroot = Path(src["source"])
            mj = mroot / ".agents" / "plugins" / "marketplace.json"
            if mj.is_file():
                for entry in json.loads(mj.read_text()).get("plugins", []):
                    if entry.get("name") == name and (entry.get("source") or {}).get("path"):
                        cand = (mroot / entry["source"]["path"]).resolve()
                        if cand.is_dir():
                            return cand
    raise PluginError(f"competitor '{ref}': not found in {cache} or a local marketplace named '{mkt}'. "
                      "Install it in Codex first, or give a folder path.")
