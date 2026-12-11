"""Filesystem locations and policies. Override the store with DECISIONTRACE_DB.

Environment overrides are validated at import, so a typo stops the server at startup
with a readable ConfigError instead of breaking pages at request time.
"""
import json
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = Path(os.environ.get("DECISIONTRACE_DB", DATA_DIR / "decisiontrace.rl"))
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


FRESHNESS_POLICY = load_freshness_policy(os.environ.get("DECISIONTRACE_FRESHNESS_POLICY"))
# A scheduled decision review shows as "due soon" this many days before its date.
REVIEW_DUE_SOON_DAYS = load_due_soon_days(os.environ.get("DECISIONTRACE_REVIEW_DUE_SOON_DAYS"))
