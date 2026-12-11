r"""Filesystem locations and policies.

Store contract (resolve_store, shared by the environment and create_app):
- nothing set: the Ledgerline demo in data/decisiontrace.rl, seeded when empty;
- DECISIONTRACE_PROJECT=<id>: that project's own store, data/projects/<id>.rl, never seeded with
  or upgraded by demo data (ledgerline-billing names the demo explicitly);
- DECISIONTRACE_DB=<path> needs DECISIONTRACE_PROJECT too: a path alone never implies the demo.
  Under the demo identity a path other than the canonical demo store is opened as it is, never
  seeded or given demo upgrades (see is_canonical_demo).
Paths are compared after canonicalisation (\\?\ prefixes removed, symlinks and junctions
resolved, case ignored on Windows) and by file identity, never as strings.

Environment overrides are validated at import, so a typo stops the server at startup
with a readable ConfigError instead of breaking pages at request time.
"""
import json
import os
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DEMO_PROJECT_ID = "ledgerline-billing"  # must match backend.seed.data.PROJECT["id"]


DEMO_DB_PATH = DATA_DIR / "decisiontrace.rl"
PROJECTS_DIR = DATA_DIR / "projects"  # every non-demo store lives here, apart from the demo store and its backups
# Windows device names: "con.rl" opens the console, not a file, whatever the folder.
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def load_project_id(raw: str | None) -> str | None:
    """A validated project id, or None when unset. The id becomes a file name, so: lower-case
    letters, digits, '-' and '_' only (no paths, dots or spaces) and no Windows device name."""
    if raw is None or not raw.strip():
        return None
    pid = raw.strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", pid):
        raise ConfigError(f"DECISIONTRACE_PROJECT must be lower-case letters, digits, '-' or '_' (max 64), not {raw!r}")
    if pid in _RESERVED:
        raise ConfigError(f"DECISIONTRACE_PROJECT cannot be {pid!r}, a reserved device name on Windows")
    return pid


def _canonical(path: str | Path) -> Path:
    r"""The real location of a path: Win32 \\?\ (and \\?\UNC\) prefixes removed, then symlinks and
    junctions resolved by the OS, which also fixes case and 8.3 short names where the path exists.
    WindowsPath comparisons ignore case. Device paths (\\.\) are refused."""
    s = os.fspath(path)
    if s[:4] in ("\\\\.\\", "//./"):
        raise ConfigError(f"A store path cannot be a device path: {s!r}")
    for prefix, repl in (("\\\\?\\UNC\\", "\\\\"), ("//?/UNC/", "//"), ("\\\\?\\", ""), ("//?/", "")):
        if s.startswith(prefix):
            s = repl + s[len(prefix):]
            break
    return Path(os.path.realpath(s))


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)  # hard links, short names, any alias
    except OSError:
        return False


def _projects_dir() -> Path:
    """The canonical project-store folder, which must be a real folder directly in data/: a symlink or
    junction (to data/ itself, say) would let a project id reach the demo store or a backup."""
    if PROJECTS_DIR.is_symlink() or PROJECTS_DIR.is_junction():
        raise ConfigError(f"{PROJECTS_DIR} is a symlink or junction; project stores need a real folder there")
    real = _canonical(PROJECTS_DIR)
    if real != _canonical(DATA_DIR) / "projects":
        raise ConfigError(f"{PROJECTS_DIR} resolves to {real}, outside its place in {DATA_DIR}")
    return real


def _protected(real: Path) -> Path | None:
    """The demo store or backup in data/ (anything there but projects/) that real is, if any."""
    if not DATA_DIR.is_dir():
        return None
    return next((f for f in DATA_DIR.iterdir() if f.name != "projects" and _same_file(real, f)), None)


def is_canonical_demo(path: str | Path) -> bool:
    """Whether path is the canonical demo store, the only one ever seeded or given demo upgrades."""
    real = _canonical(path)
    return real == _canonical(DEMO_DB_PATH) or _same_file(real, DEMO_DB_PATH)


def resolve_store(project_id: str | None, db_path: str | Path | None) -> tuple[str, Path]:
    """(project, store path) from an already validated project id and an optional explicit path.
    Inside data/ only the canonical demo store (demo) or a file directly in data/projects/ (any
    other project) may be used; outside it, a path is used as given, but never as an alias of the
    demo store or a backup for a non-demo project."""
    if db_path is not None and project_id is None:
        raise ConfigError("An explicit store path needs an explicit project: set DECISIONTRACE_PROJECT as well "
                          f"({DEMO_PROJECT_ID!r} for the demo), so a path alone never seeds demo data")
    project = project_id or DEMO_PROJECT_ID
    demo = project == DEMO_PROJECT_ID
    path = Path(db_path) if db_path is not None else DEMO_DB_PATH if demo else PROJECTS_DIR / f"{project}.rl"
    real, data = _canonical(path), _canonical(DATA_DIR)
    if demo:
        if real.is_relative_to(data) and not is_canonical_demo(real):
            raise ConfigError(f"The demo project can use only {DEMO_DB_PATH} inside {DATA_DIR}, not {path}")
        return project, path
    if (db_path is None or real.is_relative_to(data)) and real.parent != _projects_dir():
        raise ConfigError(f"Project {project!r} must keep its store directly in {PROJECTS_DIR}, not {path}: "
                          f"the rest of data/ holds the demo store and its backups")
    if (hit := _protected(real)) is not None:
        raise ConfigError(f"Project {project!r} cannot open {path}: it is {hit}, the demo store or a backup")
    return project, path
SOURCES_DIR = Path(__file__).resolve().parent / "seed" / "sources"


class ConfigError(RuntimeError):
    """An environment override is malformed."""


class FreshnessPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # strict: "90" or true is a typo to report, not a number to guess
    review_after_days: int = Field(gt=0, strict=True)  # age (from observed_at) after which the evidence should be re-checked
    warn_days: int = Field(30, ge=0, strict=True)  # how long before that date it shows as "review due soon"
    why: str = ""  # shown to users, so a flag always explains itself

    @model_validator(mode="after")
    def _warn_inside_interval(self):
        if self.warn_days >= self.review_after_days:
            raise ValueError("warn_days must be smaller than review_after_days")
        return self


# Evidence freshness, by source kind (lower case). A starting default, not a universal rule.
# A kind mapped to null (or missing) has no meaningful expiry: an ADR, RFC or postmortem
# records what was known or decided at the time, so age alone never flags it.
DEFAULT_FRESHNESS_POLICY: dict[str, dict | None] = {
    "benchmark": {"review_after_days": 180, "warn_days": 30,
                  "why": "Measurements depend on workload, data volume and infrastructure, which drift over time."},
    "review": {"review_after_days": 365, "warn_days": 30,
               "why": "Security and privacy reviews assume a system shape and exposure that change over time."},
    "adr": None,
    "rfc": None,
    "postmortem": None,
}


def load_freshness_policy(raw: str | None) -> dict[str, dict | None]:
    """Defaults, with DECISIONTRACE_FRESHNESS_POLICY (a JSON object) merged over them per kind and
    per field: {"benchmark": {"review_after_days": 90}} changes one number and keeps everything
    else; {"review": null} switches a kind off."""
    table = dict(DEFAULT_FRESHNESS_POLICY)
    if not raw or not raw.strip():
        return table
    var = "DECISIONTRACE_FRESHNESS_POLICY"
    try:
        override = json.loads(raw)
    except json.JSONDecodeError as err:
        raise ConfigError(f"{var} is not valid JSON ({err.msg} at position {err.pos})") from None
    if not isinstance(override, dict):
        raise ConfigError(f"{var} must be a JSON object mapping a source kind to a policy object or null, "
                          f"not a {type(override).__name__}")
    seen: dict[str, str] = {}
    for kind, value in override.items():
        key = kind.strip().lower()
        if not key:
            raise ConfigError(f"{var} has an empty source kind")
        if key in seen:
            raise ConfigError(f"{var} names the source kind {key!r} twice ({seen[key]!r} and {kind!r}); kinds ignore case")
        seen[key] = kind
        if value is None:
            table[key] = None
            continue
        if not isinstance(value, dict):
            raise ConfigError(f"{var}[{kind!r}] must be an object like {{\"review_after_days\": 180}} or null, "
                              f"not {json.dumps(value)}")
        try:
            table[key] = FreshnessPolicy(**{**(table.get(key) or {}), **value}).model_dump()
        except ValidationError as err:
            problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'policy'}: {e['msg']}" for e in err.errors())
            raise ConfigError(f"{var}[{kind!r}] is invalid: {problems}") from None
    return table


def load_due_soon_days(raw: str | None) -> int:
    var = "DECISIONTRACE_REVIEW_DUE_SOON_DAYS"
    if raw is None or not raw.strip():
        return 14
    try:
        days = int(raw.strip())
    except ValueError:
        raise ConfigError(f"{var} must be a whole number of days, not {raw!r}") from None
    if days < 1:
        raise ConfigError(f"{var} must be at least 1, not {days}")
    return days


PROJECT_ID, DB_PATH = resolve_store(load_project_id(os.environ.get("DECISIONTRACE_PROJECT")),
                                    os.environ.get("DECISIONTRACE_DB") or None)
FRESHNESS_POLICY = load_freshness_policy(os.environ.get("DECISIONTRACE_FRESHNESS_POLICY"))
# A scheduled decision review shows as "due soon" this many days before its date.
REVIEW_DUE_SOON_DAYS = load_due_soon_days(os.environ.get("DECISIONTRACE_REVIEW_DUE_SOON_DAYS"))
