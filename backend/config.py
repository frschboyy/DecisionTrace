"""Filesystem locations. Override the store with DECISIONTRACE_DB."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = Path(os.environ.get("DECISIONTRACE_DB", DATA_DIR / "decisiontrace.rl"))
SOURCES_DIR = Path(__file__).resolve().parent / "seed" / "sources"

# Evidence freshness, by source kind. A starting default, not a universal rule:
# override the whole table with DECISIONTRACE_FRESHNESS_POLICY (a JSON object).
#   review_after_days - age (from observed_at) after which the evidence should be re-checked;
#   warn_days         - how long before that date it shows as "review due soon";
#   why               - shown to users, so a flag always explains itself.
# A kind mapped to null (or missing) has no meaningful expiry: an ADR, RFC or
# postmortem records what was known or decided at the time, so age alone never flags it.
FRESHNESS_POLICY: dict[str, dict | None] = {
    "benchmark": {"review_after_days": 180, "warn_days": 30,
                  "why": "Measurements depend on workload, data volume and infrastructure, which drift over time."},
    "review": {"review_after_days": 365, "warn_days": 30,
               "why": "Security and privacy reviews assume a system shape and exposure that change over time."},
    "adr": None,
    "rfc": None,
    "postmortem": None,
}
if os.environ.get("DECISIONTRACE_FRESHNESS_POLICY"):
    import json
    FRESHNESS_POLICY = json.loads(os.environ["DECISIONTRACE_FRESHNESS_POLICY"])

# A scheduled decision review shows as "due soon" this many days before its date.
REVIEW_DUE_SOON_DAYS = int(os.environ.get("DECISIONTRACE_REVIEW_DUE_SOON_DAYS", "14"))
