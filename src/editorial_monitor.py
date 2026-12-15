"""Continuous self-healing monitor for the SkySakhNews production feed.

This job is intentionally independent from the publisher schedule. Every hour it
re-reads the actual state of the Telegram feed, re-runs the current editorial
policy against recent posts, edits/deletes recent v12 posts when the policy can
prove they are wrong, and records a machine-readable health report.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

import editorial_policy as policy
import news_director as director
import publication_auditor
import publisher
import schedule_guard

VERSION = "editorial-monitor-v2"
ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "state.json"
STATUS_PATH = ROOT / "monitor_status.json"
DIGEST_STATE_PATH = ROOT / "mobilization_digest_state.json"
PRODUCTION_HOURS = (7, 10, 13, 16, 19, 22)
PRODUCTION_SLOT_GRACE_MINUTES = 45
SLOT_VERDICTS_KEY = "ordinary_slot_verdicts"
SLOT_VERDICT_LIMIT = 24


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _load_state() -> Dict[str, Any]:
    if not STATE_PATH.exists():
        return {}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def _load_digest_state() -> Dict[str, Any]:
    if not DIGEST_STATE_PATH.exists():
        return {}
    try:
        value = json.loads(DIGEST_STATE_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _save_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _last_run_age_hours(state: Dict[str, Any]) -> Optional[float]:
    run = state.get("last_run") or {}
    finished = _parse_dt(run.get("finished_sakhalin"))
    if not finished:
        return None
    age = datetime.now(timezone.utc) - finished.astimezone(timezone.utc)
    return round(age.total_seconds() / 3600.0, 2)


def _latest_required_production_slot(now_local: datetime) -> Optional[datetime]:
    candidates = []
    for day_offset in (0, -1):
        day = now_local.date() + timedelta(days=day_offset)
        for hour in PRODUCTION_HOURS:
            slot = datetime(day.year, day.month, day.day, hour, 0, tzinfo=now_local.tzinfo)
            if slot + timedelta(minutes=PRODUCTION_SLOT_GRACE_MINUTES) <= now_local:
                candidates.append(slot)
    return max(candidates) if candidates else None


def _recent_required_slots(now_local: datetime) -> list[datetime]:
    """Return only the current overdue slot and its immediate predecessor.

    The ledger is evidence/reporting only. It never grants publication rights;
    schedule_guard.production_due remains authoritative for the current slot.
    """
    latest = _latest_required_production_slot(now_local)
    if latest is None:
        return []
    values = [latest]
    previous_candidates = []
    for day_offset in (0, -1):
        day = latest.date() + timedelta(days=day_offset)
        for hour in PRODUCTION_HOURS:
            slot = datetime(day.year, day.month, day.day, hour, 0, tzinfo=latest.tzinfo)
            if slot < latest:
                previous_candidates.append(slot)
    if previous_candidates:
        values.insert(0, max(previous_candidates))
    return values


def _slot_verdicts(state: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = state.get(SLOT_VERDICTS_KEY)
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): dict(value)
        for key, value in raw.items()
        if isinstance(value, Mapping)
    }


def _write_slot_verdict(
    state: Dict[str, Any],
    slot: datetime,
    *,
    status: str,
    reason: Optional[str] = None,
    finished_sakhalin: Any = None,
    checked_at_utc: Any = None,
    published: Any = None,
) -> None:
    key = schedule_guard.slot_id(slot)
    verdicts = _slot_verdicts(state)
    verdicts[key] = {
        "status": str(status or "unknown"),
        "reason": reason,
        "finished_sakhalin": finished_sakhalin,
        "checked_at_utc": checked_at_utc,
        "published": None if published is None else int(published or 0),
    }
    state[SLOT_VERDICTS_KEY] = dict(sorted(verdicts.items())[-SLOT_VERDICT_LIMIT:])


def _reconcile_slot_verdicts(
    state: Dict[str, Any],
    now_local: datetime,
) -> tuple[Dict[str, Dict[str, Any]], bool]:
    """Update durable per-slot evidence without inferring old success from a newer run."""

    before = _slot_verdicts(state)
    run = state.get("last_run") if isinstance(state.get("last_run"), dict) else {}
    attempt = (
        state.get("last_production_attempt")
        if isinstance(state.get("last_production_attempt"), dict)
        else {}
    )
    run_slot_id = schedule_guard.record_slot(run, run.get("finished_sakhalin"))
    attempt_slot_id = schedule_guard.attempt_slot(attempt, run)
    run_blocked = schedule_guard.generation_provider_unavailable(run)

    for slot in _recent_required_slots(now_local):
        key = schedule_guard.slot_id(slot)
        existing = before.get(key)
        direct_run = bool(
            run_slot_id == key and run.get("status") in (None, "ok")
        )
        direct_block = bool(
            attempt.get("status") == "blocked" and attempt_slot_id == key
        )

        # Direct evidence for this exact slot may resolve an older
        # missed/blocked/unknown verdict. A different, newer slot may not.
        if direct_run:
            _write_slot_verdict(
                state,
                slot,
                status="blocked" if run_blocked else "ok",
                reason="generation_provider_unavailable" if run_blocked else None,
                finished_sakhalin=run.get("finished_sakhalin"),
                checked_at_utc=attempt.get("checked_at_utc"),
                published=run.get("published"),
            )
            continue

        if direct_block:
            _write_slot_verdict(
                state,
                slot,
                status="blocked",
                reason=attempt.get("reason"),
                finished_sakhalin=run.get("finished_sakhalin"),
                checked_at_utc=attempt.get("checked_at_utc"),
                published=run.get("published"),
            )
            continue

        if existing is not None:
            continue

        run_slot = _parse_dt(run_slot_id)
        if run_slot and run_slot.astimezone(now_local.tzinfo) < slot:
            _write_slot_verdict(
                state,
                slot,
                status="missed",
                reason="no_completed_attempt_for_slot",
            )
            continue

        # A newer run does not prove that this older legacy slot was processed.
        _write_slot_verdict(
            state,
            slot,
            status="unknown",
            reason="legacy_slot_without_direct_evidence",
        )

    after = _slot_verdicts(state)
    return after, after != before


def _slot_issues(
    verdicts: Mapping[str, Mapping[str, Any]],
    active_slots: Optional[list[datetime]] = None,
) -> list[Dict[str, Any]]:
    active_keys = (
        {schedule_guard.slot_id(slot) for slot in active_slots}
        if active_slots is not None
        else set(verdicts)
    )
    issues = []
    for key in sorted(verdicts):
        if key not in active_keys:
            continue
        verdict = verdicts[key]
        status = str(verdict.get("status") or "")
        if status == "missed":
            issues.append({
                "type": "publisher_slot_missed",
                "slot_sakhalin": key,
                "grace_minutes": PRODUCTION_SLOT_GRACE_MINUTES,
                "reason": verdict.get("reason"),
            })
        elif status == "blocked":
            issues.append({
                "type": "publisher_blocked",
                "slot_sakhalin": key,
                "required_slot_sakhalin": key,
                "reason": verdict.get("reason"),
                "attempted_at_utc": verdict.get("checked_at_utc"),
            })
        # unknown is retained in the durable ledger but is intentionally not an
        # actionable recovery issue: absence of legacy evidence is not a miss.
    return issues


def _production_slot_for_attempt(attempted_local: datetime) -> Optional[datetime]:
    """Map an attempt timestamp to the logical production slot it was servicing.

    Recovery attempts can happen between nominal slots, so use the latest configured
    production hour at or before the attempt, falling back to the previous day's
    22:00 slot before the first daily slot.
    """
    candidates = []
    for day_offset in (0, -1):
        day = attempted_local.date() + timedelta(days=day_offset)
        for hour in PRODUCTION_HOURS:
            slot = datetime(day.year, day.month, day.day, hour, 0, tzinfo=attempted_local.tzinfo)
            if slot <= attempted_local:
                candidates.append(slot)
    return max(candidates) if candidates else None


def _publisher_slot_issue(
    run: Mapping[str, Any],
    attempt: Mapping[str, Any],
    latest_slot: Optional[datetime],
    now_local: datetime,
) -> Optional[Dict[str, Any]]:
    """Return the current publisher-slot issue, prioritizing explicit blocks."""

    if latest_slot is None:
        return None

    finished = _parse_dt(run.get("finished_sakhalin"))
    attempted = _parse_dt(attempt.get("checked_at_utc"))
    required = schedule_guard.slot_id(latest_slot)
    attempt_slot = schedule_guard.attempt_slot(attempt, run)
    completed_slot = schedule_guard.record_slot(run, run.get("finished_sakhalin"))
    # Coverage is exact: a newer slot cannot prove an older slot was processed.
    run_covers_slot = bool(
        finished and run.get("status") in (None, "ok")
        and completed_slot and completed_slot != "manual" and completed_slot == required
    )
    blocked_covers_slot = bool(
        attempt.get("status") == "blocked" and attempted
        and attempt_slot == required
    )

    if blocked_covers_slot:
        return {
            "type": "publisher_blocked",
            "slot_sakhalin": latest_slot.isoformat(timespec="minutes"),
            "required_slot_sakhalin": latest_slot.isoformat(timespec="minutes"),
            "reason": attempt.get("reason"),
            "attempted_at_utc": attempt.get("checked_at_utc"),
        }
    if not run_covers_slot:
        return {
            "type": "publisher_slot_missed",
            "slot_sakhalin": latest_slot.isoformat(timespec="minutes"),
            "grace_minutes": PRODUCTION_SLOT_GRACE_MINUTES,
            "last_finished_sakhalin": run.get("finished_sakhalin"),
        }
    return None


def _active_recent_posts(state: Dict[str, Any]):
    return [
        post
        for post in (state.get("last_posts") or [])
        if isinstance(post, dict) and not post.get("auto_deleted")
    ][-publication_auditor.MAX_AUDIT_POSTS:]


def _digest_slot_record(state: Dict[str, Any], day: str, mode: str) -> Dict[str, Any]:
    slots = state.get("slots") or {}
    day_slots = slots.get(day) or {}
    record = day_slots.get(mode)
    if isinstance(record, dict):
        return record

    if (
        state.get("status") == "ok"
        and state.get("mode") == mode
        and str(state.get("last_run_sakhalin") or "").startswith(day)
        and state.get("telegram_message_id")
    ):
        return {
            "status": "ok",
            "published_at_sakhalin": state.get("last_run_sakhalin"),
            "telegram_message_id": state.get("telegram_message_id"),
            "legacy": True,
        }
    return {}


def _digest_health(now_local: datetime) -> Dict[str, Any]:
    state = _load_digest_state()
    day = now_local.date().isoformat()
    morning = _digest_slot_record(state, day, "morning")
    evening = _digest_slot_record(state, day, "evening")
    morning_ok = bool(morning.get("status") == "ok" and morning.get("telegram_message_id"))
    evening_ok = bool(evening.get("status") == "ok" and evening.get("telegram_message_id"))

    clock = (now_local.hour, now_local.minute)
    morning_due = clock >= (8, 45)
    evening_due = clock >= (19, 45)
    missing = []
    last_attempt = state.get("last_attempt") or {}

    if morning_due and not morning_ok:
        missing.append(
            {
                "type": "mobilization_digest_missing",
                "slot": "morning",
                "expected_by_sakhalin": f"{day}T08:45:00+11:00",
                "last_attempt": last_attempt,
            }
        )
    if evening_due and not evening_ok:
        missing.append(
            {
                "type": "mobilization_digest_missing",
                "slot": "evening",
                "expected_by_sakhalin": f"{day}T19:45:00+11:00",
                "last_attempt": last_attempt,
            }
        )

    return {
        "version": state.get("version"),
        "day_sakhalin": day,
        "status": "healthy" if not missing else "error",
        "morning": {
            "due": morning_due,
            "published": morning_ok,
            "record": morning,
        },
        "evening": {
            "due": evening_due,
            "published": evening_ok,
            "record": evening,
        },
        "last_attempt": last_attempt,
        "missing": missing,
    }


def digest_recovery_mode(
    status: Mapping[str, Any],
    telegram_health: Mapping[str, Any],
) -> Optional[str]:
    """Return the missing current digest slot that is safe to recover.

    Delivery must be healthy. If both slots are missing after the evening
    deadline, recover the current evening update first instead of publishing a
    stale morning digest at night.
    """
    if telegram_health.get("status") != "healthy":
        return None
    digest_health = status.get("mobilization_digest")
    if not isinstance(digest_health, Mapping):
        return None
    missing = [
        item for item in (digest_health.get("missing") or [])
        if isinstance(item, Mapping)
        and item.get("type") == "mobilization_digest_missing"
    ]
    for slot in ("evening", "morning"):
        if any(str(item.get("slot") or "") == slot for item in missing):
            return slot
    return None


def _persist_monitor_state(
    state: Dict[str, Any],
    report: Dict[str, Any],
    *,
    persist_state: bool,
    mutated_state: bool,
    slot_verdicts_changed: bool,
) -> None:
    """Persist durable state changes even under hardened_monitor's report-only mode."""

    if persist_state:
        state["continuous_editorial_monitor"] = report
        _save_json(STATE_PATH, state)
    elif mutated_state or slot_verdicts_changed:
        _save_json(STATE_PATH, state)


def run_monitor(*, mutate: bool = True, persist_state: bool = True) -> Dict[str, Any]:
    state = _load_state()
    now_local = datetime.now(publisher.core.b.TZ)

    audit = publication_auditor.audit_recent_posts(
        state,
        category_map=publisher.core.b.CAT,
        render_caption=publisher.core.b.caption,
        mutate=mutate,
    )

    issues = []
    checked_posts = []
    for post in _active_recent_posts(state):
        candidate = {
            "title": post.get("title"),
            "title_original": post.get("title_original"),
            "source_text": post.get("source_text_excerpt") or "",
            "source": post.get("source"),
            "url": post.get("url"),
            "category_key": post.get("category_key"),
            "category": post.get("category"),
            "footer": post.get("footer"),
            "published_at": post.get("published_at"),
        }
        review = director.review_candidate(candidate)
        title_issues = policy.title_quality_issues(str(post.get("title") or ""))
        media_ok = bool(
            post.get("with_image")
            and post.get("image_url")
            and post.get("image_hash")
            and post.get("telegram_message_id") is not None
        )
        category_ok = (
            review.get("approved") is True
            and review.get("corrected_category") == post.get("category_key")
        )
        row = post.get("published_row") or {}
        contract = post.get("post_audit") or {}
        contract_ok = bool(contract.get("approved")) if row else True

        item = {
            "message_id": post.get("telegram_message_id"),
            "title": post.get("title"),
            "category_key": post.get("category_key"),
            "publisher_version": post.get("publisher_version"),
            "category_ok": category_ok,
            "title_ok": not title_issues,
            "media_ok": media_ok,
            "contract_ok": contract_ok,
            "review_reason": review.get("reason"),
            "corrected_category": review.get("corrected_category"),
            "title_issues": title_issues,
        }
        checked_posts.append(item)

        if str(post.get("publisher_version") or "").startswith("stable-v12."):
            if not category_ok:
                issues.append({"type": "category", **item})
            if title_issues:
                issues.append({"type": "title", **item})
            if not media_ok:
                issues.append({"type": "media", **item})
            if not contract_ok:
                issues.append({"type": "contract", **item})

    run = state.get("last_run") or {}
    last_run_age = _last_run_age_hours(state)
    if run.get("status") not in {None, "ok"}:
        issues.append({
            "type": "publisher_status",
            "status": run.get("status"),
            "version": run.get("version"),
        })

    # Scheduled publisher runs every three hours between 07:00 and 22:00.
    # The previous day's 22:00 run remains current until the 07:00 slot's
    # configured grace window expires; otherwise the monitor reports a false
    # stale condition between 07:00 and 07:44.
    first_slot = datetime(
        now_local.year,
        now_local.month,
        now_local.day,
        PRODUCTION_HOURS[0],
        0,
        tzinfo=now_local.tzinfo,
    )
    first_slot_due = first_slot + timedelta(minutes=PRODUCTION_SLOT_GRACE_MINUTES)
    freshness_limit = 10.5 if now_local < first_slot_due else 4.5
    if last_run_age is not None and last_run_age > freshness_limit:
        issues.append({
            "type": "publisher_stale",
            "age_hours": last_run_age,
            "limit_hours": freshness_limit,
        })

    active_slots = _recent_required_slots(now_local)
    slot_verdicts, slot_verdicts_changed = _reconcile_slot_verdicts(state, now_local)
    issues.extend(_slot_issues(slot_verdicts, active_slots))

    unresolved = int(audit.get("unresolved") or 0)
    failed_actions = list(audit.get("failed_actions") or [])
    if unresolved:
        issues.append({
            "type": "post_audit_unresolved",
            "count": unresolved,
            "items": (audit.get("unresolved_items") or [])[-8:],
        })
    if failed_actions:
        issues.append({
            "type": "post_audit_action_failure",
            "count": len(failed_actions),
            "items": failed_actions[-8:],
        })

    digest_health = _digest_health(now_local)
    issues.extend(digest_health.get("missing") or [])

    balance = director.balance_snapshot(state)
    status = "healthy" if not issues else "error"
    report = {
        "version": VERSION,
        "publisher_version": publisher.VERSION,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "checked_at_sakhalin": now_local.isoformat(timespec="seconds"),
        "status": status,
        "mutations_enabled": bool(mutate),
        "issues": issues,
        "last_run": {
            "version": run.get("version"),
            "status": run.get("status"),
            "finished_sakhalin": run.get("finished_sakhalin"),
            "age_hours": last_run_age,
            "published": run.get("published"),
        },
        "last_production_attempt": state.get("last_production_attempt") or {},
        "ordinary_slot_verdicts": slot_verdicts,
        "ordinary_slot_verdicts_changed": slot_verdicts_changed,
        "mobilization_digest": digest_health,
        "post_audit": audit,
        "recent_active_posts": checked_posts,
        "balance": balance,
    }

    mutated_state = bool((audit.get("corrected") or []) or (audit.get("deleted") or []))
    _persist_monitor_state(
        state,
        report,
        persist_state=persist_state,
        mutated_state=mutated_state,
        slot_verdicts_changed=slot_verdicts_changed,
    )
    _save_json(STATUS_PATH, report)
    return report


def main() -> None:
    mutate = os.getenv("POST_AUDIT_AUTOCORRECT", "1") == "1"
    report = run_monitor(mutate=mutate)
    print(json.dumps({
        "status": report.get("status"),
        "publisher_version": report.get("publisher_version"),
        "issues": report.get("issues"),
        "mobilization_digest": report.get("mobilization_digest"),
        "post_audit": {
            "checked": (report.get("post_audit") or {}).get("checked"),
            "corrected": len((report.get("post_audit") or {}).get("corrected") or []),
            "deleted": len((report.get("post_audit") or {}).get("deleted") or []),
            "unresolved": (report.get("post_audit") or {}).get("unresolved"),
        },
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
