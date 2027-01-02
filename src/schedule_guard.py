from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "state.json"
TZ = timezone(timedelta(hours=11))
PRODUCTION_HOURS = (7, 10, 13, 16, 19, 22)
BLOCKED_RETRY_COOLDOWN_MINUTES = 15


def _parse(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=TZ)
    except Exception:
        return None


def _load_state() -> Dict[str, Any]:
    if not STATE_PATH.exists():
        return {}
    try:
        value = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def generation_provider_unavailable(run: Dict[str, Any]) -> bool:
    """Recognize a complete AI-generation outage from durable run statistics."""

    if run.get("status") != "ok":
        return False
    stats = run.get("stats") if isinstance(run.get("stats"), dict) else {}
    published = int(run.get("published") or 0)
    director_approved = int(stats.get("director_approved") or 0)
    ai_calls = int(stats.get("ai_calls") or 0)
    ai_api_fail = int(stats.get("ai_api_fail") or 0)
    ai_budget_exhausted = int(stats.get("ai_budget_exhausted") or 0)
    unavailable_plans = max(
        int(stats.get("ai_draft_unavailable_plan") or 0),
        int(stats.get("ai_draft_empty_plan") or 0),  # pre-mixed-accounting records
    )
    telegram_fail = int(stats.get("telegram_fail") or 0)
    contract_blocked = int(stats.get("publication_contract_blocked") or 0)
    return bool(
        published == 0
        and director_approved > 0
        and ai_calls > 0
        and ai_api_fail >= ai_calls
        # A short list can exhaust every relevant adapter plan without
        # hitting the logical budget ceiling (kept for legacy run records).
        and (ai_budget_exhausted > 0 or unavailable_plans == ai_calls)
        and telegram_fail == 0
        and contract_blocked == 0
    )


def logical_slot_at(when: datetime) -> datetime:
    now = when.astimezone(TZ)
    target_hour = max((hour for hour in PRODUCTION_HOURS if hour <= now.hour), default=None)
    if target_hour is None:
        target = (now - timedelta(days=1)).replace(
            hour=PRODUCTION_HOURS[-1], minute=0, second=0, microsecond=0
        )
    else:
        target = now.replace(hour=target_hour, minute=0, second=0, microsecond=0)
    return target


def slot_id(when: datetime) -> str:
    return when.astimezone(TZ).strftime("%Y-%m-%dT%H:%M%z")


def normalize_slot_id(value: Any) -> Optional[str]:
    """Normalize +11:00/+1100 slot strings to one canonical Sakhalin id."""

    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw == "manual":
        return "manual"
    parsed = _parse(raw)
    return slot_id(parsed) if parsed else None


def record_slot(record: Dict[str, Any], fallback: Any = None) -> Optional[str]:
    """Prefer the selected slot; recover legacy records from start, then finish."""
    selected = record.get("production_slot")
    if selected:
        return normalize_slot_id(selected)
    when = _parse(record.get("started_sakhalin") or fallback)
    return slot_id(logical_slot_at(when)) if when else None


def attempt_slot(attempt: Dict[str, Any], run: Dict[str, Any]) -> Optional[str]:
    """Use legacy run start only when its completion matches this attempt."""
    attempt_time = _parse(attempt.get("checked_at_utc"))
    finish = _parse(run.get("finished_sakhalin"))
    if attempt.get("production_slot"):
        return record_slot(attempt)
    if attempt_time and finish and abs((attempt_time - finish).total_seconds()) <= 120:
        return record_slot(run, attempt.get("checked_at_utc"))
    return record_slot(attempt, attempt.get("checked_at_utc"))


def production_due(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = (now or datetime.now(TZ)).astimezone(TZ)
    if (
        os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
        and os.getenv("FORCE_PRODUCTION", "0") == "1"
    ):
        return {"due": True, "slot": "manual", "reason": "forced_workflow_dispatch"}

    target = logical_slot_at(now)
    slot = slot_id(target)
    state = _load_state()
    last_run = state.get("last_run") or {}
    finished = _parse(last_run.get("finished_sakhalin"))

    # A blocked attempt is authoritative for the slot it serviced even when
    # publisher.main() wrote a nominally successful last_run timestamp. This is
    # what distinguishes "nothing worth publishing" from "approved stories
    # existed but the generation provider failed completely".
    attempt = state.get("last_production_attempt") or {}
    attempted_at = _parse(attempt.get("checked_at_utc"))
    explicit_blocked = bool(
        attempt.get("status") == "blocked"
        and attempted_at
        and attempt_slot(attempt, last_run) == slot
    )
    legacy_generation_blocked = bool(
        finished
        and record_slot(last_run, last_run.get("finished_sakhalin")) == slot
        and generation_provider_unavailable(last_run)
    )
    blocked_covers_slot = explicit_blocked or legacy_generation_blocked
    blocked_at = attempted_at if explicit_blocked else (finished if legacy_generation_blocked else None)
    blocked_reason = (
        attempt.get("reason")
        if explicit_blocked
        else ("generation_provider_unavailable" if legacy_generation_blocked else None)
    )
    if blocked_covers_slot and blocked_at:
        age = now - blocked_at.astimezone(TZ)
        if age.total_seconds() < BLOCKED_RETRY_COOLDOWN_MINUTES * 60:
            return {
                "due": False,
                "slot": slot,
                "reason": "blocked_attempt_cooldown",
                "retry_after_minutes": round(
                    (BLOCKED_RETRY_COOLDOWN_MINUTES * 60 - age.total_seconds()) / 60,
                    1,
                ),
            }
        return {
            "due": True,
            "slot": slot,
            "reason": "blocked_attempt_retry_due",
            "blocked_reason": blocked_reason,
        }

    if (finished and last_run.get("status") in (None, "ok")
        and record_slot(last_run, last_run.get("finished_sakhalin")) == slot):
        return {
            "due": False,
            "slot": slot,
            "reason": "slot_already_processed",
            "finished_sakhalin": finished.astimezone(TZ).isoformat(timespec="seconds"),
        }

    return {"due": True, "slot": slot, "reason": "slot_missing_or_failed"}


def monitor_recovery_decision(
    status: Dict[str, Any],
    telegram: Dict[str, Any],
    state: Dict[str, Any],
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Decide whether the monitor may dispatch the publisher for this exact slot.

    Historical ledger issues remain reportable but cannot authorize a different
    current slot. The publisher guard remains authoritative for due/cooldown.
    """

    guard = production_due(now)
    guard_slot = normalize_slot_id(guard.get("slot"))
    telegram_healthy = telegram.get("status") == "healthy"

    matching_missed = False
    matching_blocked = False
    for item in (status.get("issues") or []):
        if not isinstance(item, dict):
            continue
        issue_slot = normalize_slot_id(
            item.get("slot_sakhalin") or item.get("required_slot_sakhalin")
        )
        if not guard_slot or issue_slot != guard_slot:
            continue
        issue_type = str(item.get("type") or "")
        if issue_type == "publisher_slot_missed":
            matching_missed = True
        elif issue_type == "publisher_blocked":
            matching_blocked = True

    run = state.get("last_run") if isinstance(state.get("last_run"), dict) else {}
    legacy_generation_blocked = bool(
        telegram_healthy
        and generation_provider_unavailable(run)
        and normalize_slot_id(record_slot(run, run.get("finished_sakhalin")))
        == guard_slot
    )

    recovery_intent = bool(
        matching_missed
        or (matching_blocked and telegram_healthy)
        or legacy_generation_blocked
    )
    recoverable = bool(recovery_intent and guard.get("due"))
    return {
        "recoverable": recoverable,
        "recovery_intent": recovery_intent,
        "guard": guard,
        "guard_slot": guard_slot,
        "matching_missed": matching_missed,
        "matching_blocked": matching_blocked,
        "legacy_generation_blocked": legacy_generation_blocked,
        "telegram_healthy": telegram_healthy,
    }


def _write_output(result: Dict[str, Any]) -> None:
    path = os.getenv("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("due=" + ("true" if result.get("due") else "false") + "\n")
        handle.write("slot=" + str(result.get("slot") or "") + "\n")
        handle.write("reason=" + str(result.get("reason") or "") + "\n")


def main() -> int:
    mode = (os.sys.argv[1] if len(os.sys.argv) > 1 else "production").strip().lower()
    if mode != "production":
        raise SystemExit(f"unsupported guard mode: {mode}")
    result = production_due()
    _write_output(result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
