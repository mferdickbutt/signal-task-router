"""Signal-to-Task Integration Readiness Router.

A single self-contained, deterministic reducer that consumes sanitized
buy-side signal intake receipts and emits exactly one Hive Mind
task-integration verdict per receipt.

Scope guardrails (by design):
  * No live market data, no network calls, no external APIs.
  * No wallet / user-identifying data, no credentials, no local secrets.
  * No dependence on live Task Node exports or dashboards.
  * Operates only on already-sanitized, non-identifying routing fields.

Run it directly to evaluate the embedded fixtures and print stable JSON
sorted by receipt identifier:

    python3 signal_task_router.py
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Receipt shape
# ---------------------------------------------------------------------------
# A sanitized receipt carries only the non-identifying fields needed to decide
# whether an already-cleaned signal is safe and useful enough to influence
# Task Node task generation. It intentionally excludes any market data, wallet
# data, contributor notes, or user-level evidence.

ALLOWED_TASK_SURFACES = frozenset(
    {"task_seed", "alpha_review", "mission_brief"}
)

# The complete, closed set of verdicts the reducer may emit.
ALLOWED_VERDICTS = frozenset(
    {
        "task_seed_ready",
        "route_alpha_reviewer",
        "hold_low_provenance",
        "hold_low_actionability",
        "suppress_stale_signal",
        "quarantine_privacy_leak",
        "suppress_contradiction",
        "reviewer_escalation",
    }
)

# Routing thresholds. Kept inline and explicit so the verdict for any receipt
# is fully reproducible from this file alone.
PROVENANCE_MIN = 0.60       # below this -> hold_low_provenance
ACTIONABILITY_MIN = 0.50    # below this -> hold_low_actionability
FRESHNESS_MAX_HOURS = 72    # older than this -> suppress_stale_signal


@dataclass(frozen=True)
class Receipt:
    """Sanitized intake receipt used purely for integration routing."""

    receipt_id: str
    provenance_strength: float   # 0.0 (weak) .. 1.0 (strong)
    actionability: float         # 0.0 (none) .. 1.0 (directly actionable)
    freshness_hours: int         # age of the signal in hours
    contradiction_flag: bool     # True if it conflicts with accepted signals
    privacy_flag: bool           # True if any privacy-leak risk was detected
    requested_task_surface: str  # one of ALLOWED_TASK_SURFACES


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _validate(raw: dict[str, Any]) -> Receipt | None:
    """Return a Receipt if the payload is well-formed, else None.

    A None result means the receipt is malformed or ambiguous and must be
    escalated to a human reviewer rather than silently dropped.
    """

    required = {
        "receipt_id": str,
        "provenance_strength": (int, float),
        "actionability": (int, float),
        "freshness_hours": int,
        "contradiction_flag": bool,
        "privacy_flag": bool,
        "requested_task_surface": str,
    }

    if not isinstance(raw, dict):
        return None

    # Exactly the required keys, no extras (extras imply an unknown schema).
    if set(raw.keys()) != set(required.keys()):
        return None

    for key, expected_type in required.items():
        value = raw[key]
        # bool is a subclass of int; guard numeric fields against stray bools.
        if expected_type in ((int, float), int) and isinstance(value, bool):
            return None
        if not isinstance(value, expected_type):
            return None

    prov = float(raw["provenance_strength"])
    action = float(raw["actionability"])
    fresh = int(raw["freshness_hours"])

    if not (0.0 <= prov <= 1.0):
        return None
    if not (0.0 <= action <= 1.0):
        return None
    if fresh < 0:
        return None
    if raw["requested_task_surface"] not in ALLOWED_TASK_SURFACES:
        return None
    if not str(raw["receipt_id"]).strip():
        return None

    return Receipt(
        receipt_id=str(raw["receipt_id"]),
        provenance_strength=prov,
        actionability=action,
        freshness_hours=fresh,
        contradiction_flag=bool(raw["contradiction_flag"]),
        privacy_flag=bool(raw["privacy_flag"]),
        requested_task_surface=str(raw["requested_task_surface"]),
    )


# ---------------------------------------------------------------------------
# Reducer
# ---------------------------------------------------------------------------

def route(raw: dict[str, Any]) -> str:
    """Map a single sanitized receipt to exactly one allowed verdict.

    Precedence is fixed and safety-first so the result is deterministic:
      1. malformed / ambiguous      -> reviewer_escalation
      2. privacy risk               -> quarantine_privacy_leak
      3. contradicts accepted set   -> suppress_contradiction
      4. stale                      -> suppress_stale_signal
      5. weak provenance            -> hold_low_provenance
      6. weak actionability         -> hold_low_actionability
      7. explicit alpha-review ask  -> route_alpha_reviewer
      8. otherwise                  -> task_seed_ready
    """

    receipt = _validate(raw)
    if receipt is None:
        return "reviewer_escalation"

    # Privacy is the highest-priority safety gate: quarantine before any use.
    if receipt.privacy_flag:
        return "quarantine_privacy_leak"

    if receipt.contradiction_flag:
        return "suppress_contradiction"

    if receipt.freshness_hours > FRESHNESS_MAX_HOURS:
        return "suppress_stale_signal"

    if receipt.provenance_strength < PROVENANCE_MIN:
        return "hold_low_provenance"

    if receipt.actionability < ACTIONABILITY_MIN:
        return "hold_low_actionability"

    # Signal is safe and useful. A signal that explicitly requests the
    # alpha-review surface goes to a human reviewer before seeding tasks.
    if receipt.requested_task_surface == "alpha_review":
        return "route_alpha_reviewer"

    return "task_seed_ready"


# ---------------------------------------------------------------------------
# Privacy-safe fixtures (synthetic; no real or identifying data)
# ---------------------------------------------------------------------------

FIXTURES: list[dict[str, Any]] = [
    # task_seed_ready: strong, fresh, actionable, plain task-seed surface.
    {
        "receipt_id": "rcpt-001",
        "provenance_strength": 0.91,
        "actionability": 0.80,
        "freshness_hours": 6,
        "contradiction_flag": False,
        "privacy_flag": False,
        "requested_task_surface": "task_seed",
    },
    # route_alpha_reviewer: passes all gates but explicitly asks for alpha review.
    {
        "receipt_id": "rcpt-002",
        "provenance_strength": 0.88,
        "actionability": 0.72,
        "freshness_hours": 12,
        "contradiction_flag": False,
        "privacy_flag": False,
        "requested_task_surface": "alpha_review",
    },
    # hold_low_provenance: actionable and fresh but provenance below threshold.
    {
        "receipt_id": "rcpt-003",
        "provenance_strength": 0.41,
        "actionability": 0.77,
        "freshness_hours": 9,
        "contradiction_flag": False,
        "privacy_flag": False,
        "requested_task_surface": "task_seed",
    },
    # hold_low_actionability: trustworthy and fresh but not actionable enough.
    {
        "receipt_id": "rcpt-004",
        "provenance_strength": 0.83,
        "actionability": 0.22,
        "freshness_hours": 18,
        "contradiction_flag": False,
        "privacy_flag": False,
        "requested_task_surface": "mission_brief",
    },
    # suppress_stale_signal: otherwise strong but older than the freshness cap.
    {
        "receipt_id": "rcpt-005",
        "provenance_strength": 0.90,
        "actionability": 0.85,
        "freshness_hours": 240,
        "contradiction_flag": False,
        "privacy_flag": False,
        "requested_task_surface": "task_seed",
    },
    # quarantine_privacy_leak: privacy flag dominates every other field.
    {
        "receipt_id": "rcpt-006",
        "provenance_strength": 0.95,
        "actionability": 0.90,
        "freshness_hours": 2,
        "contradiction_flag": False,
        "privacy_flag": True,
        "requested_task_surface": "task_seed",
    },
    # suppress_contradiction: conflicts with the accepted signal set.
    {
        "receipt_id": "rcpt-007",
        "provenance_strength": 0.87,
        "actionability": 0.79,
        "freshness_hours": 10,
        "contradiction_flag": True,
        "privacy_flag": False,
        "requested_task_surface": "task_seed",
    },
    # reviewer_escalation: malformed receipt (negative age, out-of-range
    # actionability, unknown surface) -> cannot be routed automatically.
    {
        "receipt_id": "rcpt-008",
        "provenance_strength": 1.4,
        "actionability": -0.3,
        "freshness_hours": -5,
        "contradiction_flag": False,
        "privacy_flag": False,
        "requested_task_surface": "unknown_surface",
    },
    # reviewer_escalation: ambiguous receipt (missing required fields).
    {
        "receipt_id": "rcpt-009",
        "provenance_strength": 0.75,
        "requested_task_surface": "task_seed",
    },
    # reviewer_escalation: boolean smuggled into a numeric field. Because bool
    # subclasses int, True/False would otherwise coerce to 1.0/0.0 and silently
    # route; the explicit bool guard in _validate rejects it instead.
    {
        "receipt_id": "rcpt-010",
        "provenance_strength": True,
        "actionability": 0.80,
        "freshness_hours": 6,
        "contradiction_flag": False,
        "privacy_flag": False,
        "requested_task_surface": "task_seed",
    },
]


def evaluate(receipts: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Route every receipt and return verdicts sorted by receipt identifier."""

    results: list[dict[str, str]] = []
    for raw in receipts:
        rid = str(raw.get("receipt_id", "")) if isinstance(raw, dict) else ""
        verdict = route(raw)
        assert verdict in ALLOWED_VERDICTS, f"illegal verdict: {verdict!r}"
        results.append({"receipt_id": rid, "verdict": verdict})

    return sorted(results, key=lambda r: r["receipt_id"])


def main() -> None:
    verdicts = evaluate(FIXTURES)
    print(json.dumps(verdicts, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
