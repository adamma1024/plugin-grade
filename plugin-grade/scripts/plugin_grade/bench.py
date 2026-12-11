"""Load and validate .plugin-grade/bench.toml.

Every error names the field and says how to fix it, so the Codex skill that
drafts the file can repair it without guessing.
"""
from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CHECK_KINDS = ("run", "grep", "not_grep", "file_exists", "output_contains", "output_regex")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh")


class BenchError(ValueError):
    """bench.toml is missing something or has a wrong value."""


@dataclass(frozen=True)
class ModelSpec:
    """`model[@provider][:effort]`, e.g. `gpt-6.2-sol:low` or `sonnet@gateway`."""

    raw: str
    model: str
    provider: str | None = None
    effort: str | None = None

    @staticmethod
    def parse(raw: str) -> "ModelSpec":
        if not isinstance(raw, str) or not raw.strip():
            raise BenchError("models: each entry must be a non-empty string like 'gpt-6.2-sol' or 'gpt-6-luna:low'")
        text = raw.strip()
        effort = None
        if ":" in text:
            text, effort = text.rsplit(":", 1)
            if effort not in EFFORTS:
                raise BenchError(f"models: '{raw}' has effort '{effort}'; use one of {', '.join(EFFORTS)}")
        provider = None
        if "@" in text:
            text, provider = text.split("@", 1)
            if not provider:
                raise BenchError(f"models: '{raw}' has an empty provider after '@'")
        if not text:
            raise BenchError(f"models: '{raw}' has no model name")
        return ModelSpec(raw=raw.strip(), model=text, provider=provider, effort=effort)


@dataclass
class Check:
    kind: str
    spec: object

    def label(self) -> str:
        if self.kind == "run":
            return f"run: {self.spec}"
        if self.kind in ("grep", "not_grep"):
            return f"{self.kind}: {self.spec['re']} in {self.spec['file']}"
        return f"{self.kind}: {self.spec}"


@dataclass
class Criterion:
    id: str
    ask: str
    weight: float = 1.0
    anchors: dict = field(default_factory=dict)  # "1".."5" -> description


@dataclass
class Case:
    id: str
    prompt: str
    workspace: Path | None
    checks: list[Check]
    rubric: list[Criterion]
    timeout_sec: int
    network: bool = False


@dataclass
class Geo:
    questions: list[str]
    off_topic: list[str]
    recommend: list[str]
    competitors: list[str]
    holdout: float = 0.0
    web_search: bool = False
    workspace: Path | None = None  # folder discovery trials start in (read-only)


@dataclass
class Bench:
    path: Path
    plugin: Path
    models: list[ModelSpec]
    trials: int
    parallel: int
    timeout_sec: int
    judges: list[ModelSpec]
    geo: Geo | None
    cases: list[Case]
    providers: dict
    weights: dict
    pass_lines: dict

    @property
    def root(self) -> Path:
        return self.path.parent


DEFAULT_PASS = {
    "selection": 60.0,     # % of on-topic questions that open the plugin
    "false_trigger": 10.0, # % of off-topic probes that open it (max)
    "rec_share": 20.0,     # % of recommendation answers that name it
    "score": 60.0,         # bench score with the plugin, 0-100
    "lift": 10.0,          # points gained over no plugin
    "pass_k": 50.0,        # % of cases where every trial passes all checks
}


def split_of(question: str, holdout: float) -> str:
    """Stable train/holdout split by hash, so variants are judged on unseen questions."""
    if holdout <= 0:
        return "train"
    h = int(hashlib.sha1(question.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "holdout" if h < holdout else "train"


def _list_of_str(value, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise BenchError(f"{where}: must be a list of non-empty strings")
    return [v.strip() for v in value]


def _check(raw, where: str) -> Check:
    if not isinstance(raw, dict) or len(raw) != 1:
        raise BenchError(f"{where}: each check is a table with exactly one of {', '.join(CHECK_KINDS)}")
    kind, spec = next(iter(raw.items()))
    if kind not in CHECK_KINDS:
        raise BenchError(f"{where}: unknown check '{kind}'; use one of {', '.join(CHECK_KINDS)}")
    if kind in ("grep", "not_grep"):
        if not isinstance(spec, dict) or not spec.get("file") or not spec.get("re"):
            raise BenchError(f"{where}: {kind} needs {{ file = \"glob\", re = \"regex\" }}")
    elif not isinstance(spec, str) or not spec.strip():
        raise BenchError(f"{where}: {kind} needs a non-empty string")
    pattern = spec["file"] if kind in ("grep", "not_grep") else spec if kind == "file_exists" else None
    if pattern is not None and (Path(pattern).is_absolute() or ".." in Path(pattern).parts):
        raise BenchError(f"{where}: {pattern!r} must be a relative path inside the workspace")
    rx = spec["re"] if kind in ("grep", "not_grep") else spec if kind == "output_regex" else None
    if rx is not None:
        try:
            re.compile(rx)
        except re.error as e:
            raise BenchError(f"{where}: bad regex {rx!r}: {e}") from e
    return Check(kind=kind, spec=spec)


def _criterion(raw, where: str) -> Criterion:
    if not isinstance(raw, dict):
        raise BenchError(f"{where}: each rubric line is a table with id and ask")
    cid, ask = raw.get("id"), raw.get("ask")
    if not isinstance(cid, str) or not cid.strip():
        raise BenchError(f"{where}: rubric line needs id = \"short-name\"")
    if not isinstance(ask, str) or not ask.strip():
        raise BenchError(f"{where}.{cid}: rubric line needs ask = \"what a good answer does\"")
    weight = raw.get("weight", 1)
    if not isinstance(weight, (int, float)) or weight <= 0:
        raise BenchError(f"{where}.{cid}: weight must be a positive number")
    anchors = {k: str(v) for k, v in raw.items() if k in ("1", "2", "3", "4", "5")}
    return Criterion(id=cid.strip(), ask=ask.strip(), weight=float(weight), anchors=anchors)


CASE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _bool(value, where: str, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise BenchError(f"{where}: must be true or false without quotes")
    return value


def load(path: str | Path) -> Bench:
    path = Path(path).resolve()
    if not path.is_file():
        raise BenchError(f"{path}: not found. Run the grade-setup skill to draft it.")
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise BenchError(f"{path.name}: not valid TOML ({e})") from e
    root = path.parent

    plugin_rel = data.get("plugin")
    if not isinstance(plugin_rel, str):
        raise BenchError("plugin: set it to the plugin folder, relative to bench.toml (usually \"..\")")
    plugin = (root / plugin_rel).resolve()
    if not plugin.is_dir():
        raise BenchError(f"plugin: {plugin} is not a folder")

    models = [ModelSpec.parse(m) for m in _list_of_str(data.get("models"), "models")]
    if not models:
        raise BenchError("models: list at least one model, e.g. [\"gpt-6.2-sol\", \"gpt-6-luna:low\"]")
    raws = [m.raw for m in models]
    if len(set(raws)) != len(raws):
        raise BenchError(f"models: {sorted({r for r in raws if raws.count(r) > 1})} listed twice; list each model once")
    judges = [ModelSpec.parse(m) for m in _list_of_str(data.get("judges"), "judges")]

    def pos_int(key, default, lo=1, hi=1000):
        v = data.get(key, default)
        if not isinstance(v, int) or not lo <= v <= hi:
            raise BenchError(f"{key}: must be a whole number from {lo} to {hi}")
        return v

    trials = pos_int("trials", 2, hi=20)
    parallel = pos_int("parallel", 4, hi=32)
    timeout = pos_int("timeout_sec", 600, lo=30, hi=7200)

    geo = None
    if "geo" in data:
        g = data["geo"]
        if not isinstance(g, dict):
            raise BenchError("[geo]: must be a table")
        questions = _list_of_str(g.get("questions"), "geo.questions")
        if not questions:
            raise BenchError("geo.questions: list the questions your users ask (at least one)")
        holdout = g.get("holdout", 0.0)
        if not isinstance(holdout, (int, float)) or not 0 <= holdout < 1:
            raise BenchError("geo.holdout: a fraction from 0 to under 1, e.g. 0.3")
        geo = Geo(
            questions=questions,
            off_topic=_list_of_str(g.get("off_topic"), "geo.off_topic"),
            recommend=_list_of_str(g.get("recommend"), "geo.recommend"),
            competitors=_list_of_str(g.get("competitors"), "geo.competitors"),
            holdout=float(holdout),
            web_search=_bool(g.get("web_search"), "geo.web_search"),
        )
        gws = g.get("workspace")
        if gws is not None:
            if not isinstance(gws, str) or not (root / gws).is_dir():
                raise BenchError(f"geo.workspace: {root / str(gws)} is not a folder. Point it at a small project like the "
                                 "ones your users have open, so questions such as 'deploy this app' make sense.")
            geo.workspace = (root / gws).resolve()

    cases: list[Case] = []
    seen = set()
    for i, raw in enumerate(data.get("cases", []) or []):
        where = f"cases[{i}]"
        if not isinstance(raw, dict):
            raise BenchError(f"{where}: must be a table ([[cases]])")
        cid = raw.get("id")
        if not isinstance(cid, str) or not CASE_ID.match(cid):
            raise BenchError(f"{where}: id must be a short name of letters, digits, '.', '_' or '-' (up to 64), e.g. \"deploy-staging\"")
        if cid in seen:
            raise BenchError(f"{where}: id '{cid}' is used twice")
        seen.add(cid)
        where = f"cases.{cid}"
        prompt = raw.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise BenchError(f"{where}: needs prompt = \"what the user asks Codex to do\"")
        ws = raw.get("workspace")
        ws_path = None
        if ws is not None:
            ws_path = (root / ws).resolve()
            if not ws_path.is_dir():
                raise BenchError(f"{where}.workspace: {ws_path} is not a folder")
        checks = [_check(c, f"{where}.checks[{j}]") for j, c in enumerate(raw.get("checks", []) or [])]
        rubric = [_criterion(c, f"{where}.rubric[{j}]") for j, c in enumerate(raw.get("rubric", []) or [])]
        ids = [c.id for c in rubric]
        if len(set(ids)) != len(ids):
            raise BenchError(f"{where}.rubric: ids must be unique")
        if not checks and not rubric:
            raise BenchError(f"{where}: add at least one check or one rubric line, or nothing can be scored")
        t = raw.get("timeout_sec", timeout)
        if not isinstance(t, int) or not 30 <= t <= 7200:
            raise BenchError(f"{where}.timeout_sec: whole number from 30 to 7200")
        cases.append(Case(cid, prompt.strip(), ws_path, checks, rubric, t, _bool(raw.get("network"), f"{where}.network")))

    if any(c.rubric for c in cases) and not judges:
        raise BenchError("judges: rubric lines need at least one judge model, e.g. judges = [\"gpt-6.2-astra\"]")

    providers = data.get("providers", {}) or {}
    if not isinstance(providers, dict):
        raise BenchError("[providers]: must be a table of tables")
    for name, prov in providers.items():
        if not isinstance(prov, dict) or not all(isinstance(v, (str, int, float, bool, dict, list)) for v in prov.values()):
            raise BenchError(f"providers.{name}: must be a table like [providers.{name}] with base_url = \"...\", env_key = \"...\"")
    for m in models + judges:
        if m.provider and m.provider not in providers:
            raise BenchError(f"models: '{m.raw}' uses provider '{m.provider}', but [providers.{m.provider}] is not defined")

    score = data.get("score", {})
    if not isinstance(score, dict):
        raise BenchError("score: must be a table, e.g. [score] checks = 1, rubric = 1")
    for k, v in score.items():
        if k not in ("checks", "rubric") or isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            raise BenchError(f"score.{k}: only checks and rubric, each a weight of 0 or more")
    if score and not sum(score.get(k, 1.0) for k in ("checks", "rubric")) > 0:
        raise BenchError("score: checks and rubric cannot both be 0")
    weights = {"checks": 1.0, "rubric": 1.0, **score}
    pl = data.get("pass", {})
    if not isinstance(pl, dict):
        raise BenchError("pass: must be a table, e.g. [pass] selection = 60")
    for k, v in pl.items():
        if k not in DEFAULT_PASS:
            raise BenchError(f"pass.{k}: unknown; use {', '.join(DEFAULT_PASS)}")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not -100 <= v <= 100:
            raise BenchError(f"pass.{k}: a number of points from -100 to 100")
    pass_lines = {**DEFAULT_PASS, **pl}
    if geo is None and not cases:
        raise BenchError("bench.toml has neither [geo] nor [[cases]]; add at least one")
    return Bench(path, plugin, models, trials, parallel, timeout, judges, geo, cases, providers, weights, pass_lines)
