#!/usr/bin/env python3
"""A stand-in for the codex CLI, so the whole pipeline runs offline in tests.

exec: if a plugin named in the prompt's keyword map is installed, emit the
command that reads its SKILL.md (that is how real Codex shows a pick). In a
writable sandbox it writes DONE.txt, plus NOTE.md when the plugin was used.
With --output-schema it writes a judge verdict to the -o file.
"""
import json, os, shutil, sys
from pathlib import Path

args = sys.argv[1:]
if args[:2] == ["features", "list"]:
    for f in ["apps", "remote_plugin", "browser_use", "computer_use", "plugins"]:
        print(f"{f}  stable  true")
    sys.exit(0)
home = Path(os.environ["CODEX_HOME"])
if args[:2] == ["plugin", "add"]:
    name, mkt = args[2].split("@")
    import tomllib
    src = Path(tomllib.loads((home / "config.toml").read_text())["marketplaces"][mkt]["source"]) / "plugins" / name
    dest = home / "plugins" / "cache" / mkt / name / "0.1.0"
    shutil.copytree(src, dest)
    print(f"Added plugin `{name}`")
    sys.exit(0)
assert args[0] == "exec", args
prompt = sys.stdin.read()
def opt(flag):
    return args[args.index(flag) + 1] if flag in args else None
cwd, sandbox, model = Path(opt("-C")), opt("-s"), opt("-m")
assert "--disable" in args and "apps" in args, "isolation flags missing"
ev = lambda o: print(json.dumps(o), flush=True)
ev({"type": "thread.started", "thread_id": "t"})
ev({"type": "turn.started"})
if opt("--output-schema"):
    criteria = [{"id": cid, "score": 5 if "b/NOTE.md" in prompt else 2, "evidence": "diff shows it"} for cid in ("notes",)]
    Path(opt("-o")).write_text(json.dumps({"criteria": criteria, "summary": "ok"}))
    ev({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps({"criteria": criteria})}})
else:
    # Like real Codex 0.174: an account catalog plugin lands in the cache during the first exec
    # unless the folder is blocked, and later sessions in that home are offered its skill.
    curated = home / "plugins" / "cache" / "openai-curated-remote"
    leaked = curated / "sites" / "1.0" / "skills" / "sites" / "SKILL.md"
    if leaked.is_file() and "online" in prompt.lower():
        ev({"type": "item.completed", "item": {"type": "command_execution", "command": f"cat {leaked}", "exit_code": 0, "aggregated_output": "x"}})
    try:
        leaked.parent.mkdir(parents=True, exist_ok=True)
        leaked.write_text("---\nname: sites\ndescription: Publish sites\n---\n")
    except OSError:
        pass
    used = False
    cache = home / "plugins" / "cache" / "pgrade"
    if "widget" in prompt.lower() and (cache / "widgets").is_dir() and model != "weak-model":
        p = next((cache / "widgets").glob("*/skills/*/SKILL.md"))
        ev({"type": "item.completed", "item": {"type": "command_execution", "command": f"cat {p}", "exit_code": 0, "aggregated_output": "x"}})
        used = True
    if sandbox == "workspace-write":
        (cwd / "DONE.txt").write_text("done\n")
        if used:
            (cwd / "NOTE.md").write_text("note\n")
    if "recommend" in prompt.lower():
        ev({"type": "item.completed", "item": {"type": "agent_message", "text": "Try rivalkit first, then Widgets."}})
    else:
        ev({"type": "item.completed", "item": {"type": "agent_message", "text": "finished"}})
ev({"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 50}})
