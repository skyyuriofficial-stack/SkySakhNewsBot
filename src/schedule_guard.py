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
CATCHUP_HORIZON_HOURS = 12
SLOT_VERDICTS_KEY = "ordinary_slot_verdicts"
SLOT_VERDICT_LIMIT = 24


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


def record_slot(record: Dict[str, Any], fallback: Any = None) -> Optional[str]:
    """Prefer the selected slot; recover legacy records from start, then finish."""
    selected = record.get("production_slot")
    if selected:
        return str(selected)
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


def slot_verdicts(state: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = state.get(SLOT_VERDICTS_KEY)
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): dict(value)
        for key, value in raw.items()
        if isinstance(value, dict)
    }


def record_slot_verdict(
    state: Dict[str, Any],
    slot: Optional[str],
    *,
    status: str,
    reason: Optional[str] = None,
    finished_sakhalin: Any = None,
    checked_at_utc: Any = None,
    published: Any = None,
) -> None:
    """Persist an exact ordinary-slot verdict without letting newer slots erase it."""

    if not slot or slot == "manual":
        return
    when = _parse(slot)
    if when is None:
        return
    normalized = slot_id(when)
    verdicts = slot_verdicts(state)
    verdicts[normalized] = {
        "status": str(status or "unknown"),
        "reason": reason,
        "finished_sakhalin": finished_sakhalin,
        "checked_at_utc": checked_at_utc,
        "published": None if published is None else int(published or 0),
    }
    ordered = sorted(verdicts.items(), key=lambda item: item[0])[-SLOT_VERDICT_LIMIT:]
    state[SLOT_VERDICTS_KEY] = dict(ordered)


def _configured_slots_between(
    after: Optional[datetime],
    through: datetime,
) -> list[datetime]:
    through = through.astimezone(TZ)
    if after is None:
        return [through]
    after = after.astimezone(TZ)
    if through <= after:
        return []
    if (through - after).total_seconds() > CATCHUP_HORIZON_HOURS * 3600:
        return [through]

    values = []
    day = after.date()
    while day <= through.date():
        for hour in PRODUCTION_HOURS:
            candidate = datetime(day.year, day.month, day.day, hour, 0, tzinfo=TZ)
            if after < candidate <= through:
                values.append(candidate)
        day += timedelta(days=1)
    return values


def _oldest_recoverable_slot(
    state: Dict[str, Any],
    latest: datetime,
    last_run: Dict[str, Any],
) -> datetime:
    """Choose the oldest unresolved slot in the bounded catch-up window."""

    lower_bound = latest - timedelta(hours=CATCHUP_HORIZON_HOURS)
    unresolved = []
    for key, verdict in slot_verdicts(state).items():
        when = _parse(key)
        if when is None:
            continue
        when = when.astimezone(TZ)
        if not (lower_bound <= when <= latest):
            continue
        if str(verdict.get("status") or "") in {"missed", "blocked", "failed"}:
            unresolved.append(when)
    if unresolved:
        return min(unresolved)

    anchor_id = record_slot(last_run, last_run.get("finished_sakhalin"))
    anchor = _parse(anchor_id)
    candidates = _configured_slots_between(anchor, latest)
    return candidates[0] if candidates else latest


def production_due(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = (now or datetime.now(TZ)).astimezone(TZ)
    if (
        os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
        and os.getenv("FORCE_PRODUCTION", "0") == "1"
    ):
        return {"due": True, "slot": "manual", "reason": "forced_workflow_dispatch"}

    latest = logical_slot_at(now)
    state = _load_state()
    last_run = state.get("last_run") or {}
    target = _oldest_recoverable_slot(state, latest, last_run)
    slot = slot_id(target)
    finished = _parse(last_run.get("finished_sakhalin"))
    verdict = slot_verdicts(state).get(slot) or {}

    # A blocked attempt is authoritative for the slot it serviced even when
    # publisher.main() wrote a nominally successful last_run timestamp. This is
    # what distinguishes "nothing worth publishing" from "approved stories
    # existed but the generation provider failed completely".
    attempt = state.get("last_production_attempt") or {}
    attempted_at = _parse(attempt.get("checked_at_utc"))
    verdict_blocked_at = _parse(
        verdict.get("checked_at_utc") or verdict.get("finished_sakhalin")
    )
    verdict_blocked = str(verdict.get("status") or "") == "blocked"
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
    blocked_covers_slot = verdict_blocked or explicit_blocked or legacy_generation_blocked
    blocked_at = (
        verdict_blocked_at
        if verdict_blocked
        else (attempted_at if explicit_blocked else (finished if legacy_generation_blocked else None))
    )
    blocked_reason = (
        verdict.get("reason")
        if verdict_blocked
        else (
            attempt.get("reason")
            if explicit_blocked
            else ("generation_provider_unavailable" if legacy_generation_blocked else None)
        )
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

    verdict_ok = str(verdict.get("status") or "") == "ok"
    last_run_ok = bool(
        finished
        and last_run.get("status") in (None, "ok")
        and record_slot(last_run, last_run.get("finished_sakhalin")) == slot
        and not generation_provider_unavailable(last_run)
    )
    if verdict_ok or last_run_ok:
        return {
            "due": False,
            "slot": slot,
            "reason": "slot_already_processed",
            "finished_sakhalin": (
                str(verdict.get("finished_sakhalin") or "")
                or finished.astimezone(TZ).isoformat(timespec="seconds")
            ),
        }

    return {"due": True, "slot": slot, "reason": "slot_missing_or_failed"}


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
