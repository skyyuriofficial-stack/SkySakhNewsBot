"""Canonical SkySakhNews production runner with mandatory editorial verification."""

from __future__ import annotations

import os
import random
import re
import time
from typing import Any, Dict, Optional

import category_reconciler as reconciler
import editorial_gate as gate
import production as prod

VERSION = "stable-v10.2"
prod.VERSION = VERSION
prod.core.VERSION = VERSION
core = prod.core

AI_AUDIT_BUDGET = max(0, int(os.getenv("EDITORIAL_AUDIT_AI_BUDGET", "2")))
_AI_AUDIT_CALLS = 0
AUDIT_BY_URL: Dict[str, Dict[str, Any]] = {}

for key in (
    "editorial_prechecked",
    "editorial_gate_checked",
    "editorial_gate_pass",
    "editorial_gate_reject",
    "editorial_gate_fallback",
    "editorial_gate_ai_calls",
    "editorial_gate_ai_fail",
    "editorial_title_reject",
    "editorial_category_reject",
    "editorial_meaning_reject",
    "editorial_reclassified",
    "editorial_offtopic_reject",
    "openrouter_empty_content",
    "ai_draft_empty_plan",
    "ai_draft_unavailable_plan",
    "openrouter_model_fallback",
    "openrouter_attempts",
    "openrouter_retries",
    "openrouter_invalid_json",
    "openrouter_success",
    "openrouter_circuit_open",
    "editorial_grounded_translation_fallback",
):
    core.b.STATS.setdefault(key, 0)


def _message_text(message: Any) -> Optional[str]:
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return content.strip()
    if isinstance(content, list):
        pieces = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str) and text.strip():
                    pieces.append(text.strip())
            elif isinstance(item, str) and item.strip():
                pieces.append(item.strip())
        if pieces:
            return "\n".join(pieces)
    return None


_OPENROUTER_CIRCUIT_OPEN = False
_OPENROUTER_CIRCUIT_REASON = ""
# JSON succeeded on this explicitly free model in run #1233 (selection).
# Draft success is not assumed: keep the router after it and the same cap.
_ORDINARY_DRAFT_FREE_MODEL = "google/gemma-4-26b-a4b-it:free"


def _openrouter_model_plan():
    "Build a bounded plan without silently switching to a paid model."
    raw_primary = os.getenv("OPENROUTER_MODEL", "").strip()
    raw_fallbacks = os.getenv("OPENROUTER_FALLBACK_MODELS", "").strip()
    configured = [
        value.strip()
        for value in (raw_primary + "," + raw_fallbacks).split(",")
        if value.strip()
    ]
    try:
        max_attempts = int(os.getenv("OPENROUTER_MAX_ATTEMPTS", "3"))
    except ValueError:
        max_attempts = 3
    max_attempts = max(1, min(6, max_attempts))

    retired = {"z-ai/glm-5.2:free"}
    plan = []
    for model in configured:
        if model in retired:
            continue
        if model not in plan:
            plan.append(model)
    # Never silently switch to a paid model. The free router is the only
    # implicit fallback; retired free model ids are skipped completely.
    if "openrouter/free" not in plan:
        plan.append("openrouter/free")
    if prod.ORDINARY_DRAFT.get() and plan == ["openrouter/free"]:
        plan.append(_ORDINARY_DRAFT_FREE_MODEL)

    while len(plan) < max_attempts:
        plan.append("openrouter/free")
    return plan[:max_attempts]


def _retry_delay_seconds(response, attempt):
    headers = getattr(response, "headers", {}) or {}
    retry_after = headers.get("Retry-After") or headers.get("retry-after")
    if retry_after:
        try:
            return max(0.0, min(15.0, float(retry_after)))
        except (TypeError, ValueError):
            pass

    try:
        base = float(os.getenv("OPENROUTER_RETRY_BASE_SECONDS", "1.0"))
    except ValueError:
        base = 1.0
    base = max(0.0, min(5.0, base))
    jitter = 0.0 if base == 0 else random.uniform(0.0, min(0.35, base / 2))
    return min(12.0, base * (2 ** attempt) + jitter)


def _is_json_object(text):
    try:
        return isinstance(core.b.parse_obj(text), dict)
    except Exception:
        return False


def _empty_draft_details(payload, choice):
    # Allowlisted response metadata only. Never log the prompt, response body,
    # message content, request headers, or reasoning text.
    returned_model = payload.get("model")
    if not isinstance(returned_model, str) or not re.fullmatch(
        r"[a-zA-Z0-9._-]+/[a-zA-Z0-9._:-]{1,100}", returned_model
    ):
        returned_model = "unknown"
    reason = choice.get("finish_reason")
    if reason not in ("stop", "length", "tool_calls", "content_filter", "error"):
        reason = "unknown"
    usage = payload.get("usage")
    completion = usage.get("completion_tokens") if isinstance(usage, dict) else None
    if type(completion) is not int or completion < 0:
        completion = "unknown"
    return f"returned_model={returned_model} finish_reason={reason} completion_tokens={completion}"


def resilient_openrouter(messages, max_tokens=1100):
    global _OPENROUTER_CIRCUIT_OPEN, _OPENROUTER_CIRCUIT_REASON

    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is missing")
    if _OPENROUTER_CIRCUIT_OPEN:
        raise RuntimeError(
            "OpenRouter circuit is open for this run: "
            + (_OPENROUTER_CIRCUIT_REASON or "previous attempts failed")
        )

    plan = _openrouter_model_plan()
    errors = []
    empty_replies = 0
    throttled_replies = 0

    for attempt, model in enumerate(plan):
        core.b.STATS["openrouter_attempts"] += 1
        response = None
        stop_immediately = False

        try:
            response = core.b.requests.post(
                core.b.OPENROUTER_URL,
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://t.me/SkySakhNews",
                    "X-OpenRouter-Title": "SkySakhNews",
                },
                json={
                    "model": model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "stream": False,
                    "response_format": {"type": "json_object"},
                    "provider": {
                        "require_parameters": True,
                        "allow_fallbacks": True,
                    },
                },
                timeout=90,
            )

            if response.status_code >= 400:
                if response.status_code == 429:
                    throttled_replies += 1
                detail = (response.text or "")[:300]
                errors.append(f"{model}: HTTP {response.status_code}: {detail}")
                if response.status_code in {401, 403}:
                    stop_immediately = True
            else:
                payload = response.json()
                if not isinstance(payload, dict):
                    errors.append(f"{model}: response is not an object")
                elif payload.get("error"):
                    errors.append(f"{model}: API error: {str(payload.get('error'))[:300]}")
                else:
                    choices = payload.get("choices")
                    if not isinstance(choices, list) or not choices:
                        errors.append(f"{model}: missing choices")
                    else:
                        first = choices[0] if isinstance(choices[0], dict) else {}
                        text = _message_text(first.get("message"))
                        if not text:
                            alternative = first.get("text")
                            if isinstance(alternative, str) and alternative.strip():
                                text = alternative.strip()

                        if not text:
                            core.b.STATS["openrouter_empty_content"] += 1
                            empty_replies += 1
                            detail = f"{model}: empty message content"
                            if prod.ORDINARY_DRAFT.get():
                                detail += " (" + _empty_draft_details(payload, first) + ")"
                            errors.append(detail)
                        elif not _is_json_object(text):
                            core.b.STATS["openrouter_invalid_json"] += 1
                            errors.append(f"{model}: invalid JSON object")
                        else:
                            used_model = str(payload.get("model") or model)
                            core.b.STATS["openrouter_success"] += 1
                            if attempt > 0:
                                core.b.STATS["openrouter_model_fallback"] += 1
                            core.b.log(
                                "OpenRouter JSON accepted: "
                                f"{used_model} (attempt {attempt + 1}/{len(plan)})"
                            )
                            return text
        except Exception as exc:
            errors.append(
                f"{model}: {type(exc).__name__}: {str(exc)[:300]}"
            )

        if stop_immediately:
            break
        if attempt + 1 < len(plan):
            core.b.STATS["openrouter_retries"] += 1
            delay = _retry_delay_seconds(response, attempt)
            if delay > 0:
                time.sleep(delay)

    if prod.ORDINARY_DRAFT.get():
        if empty_replies == len(plan):
            core.b.STATS["ai_draft_empty_plan"] += 1
        # A provider may alternate HTTP 200 with no final text and an upstream
        # HTTP 429; this remains a failed draft, not a quiet editorial cycle.
        if empty_replies + throttled_replies == len(plan):
            core.b.STATS["ai_draft_unavailable_plan"] += 1
    _OPENROUTER_CIRCUIT_REASON = " | ".join(errors[-4:]) or "unknown failure"
    # Empty output, malformed JSON, 429s and provider outages are transient.
    # Do not poison the rest of the release. Only credentials/authorization
    # errors open the run-level circuit.
    auth_failure = any("HTTP 401" in error or "HTTP 403" in error for error in errors)
    if auth_failure:
        _OPENROUTER_CIRCUIT_OPEN = True
        core.b.STATS["openrouter_circuit_open"] = 1
    raise RuntimeError("OpenRouter failed: " + _OPENROUTER_CIRCUIT_REASON)


core.b.openrouter = resilient_openrouter


def _independent_ai_review(candidate, row):
    global _AI_AUDIT_CALLS
    if _AI_AUDIT_CALLS >= AI_AUDIT_BUDGET:
        return None

    _AI_AUDIT_CALLS += 1
    core.b.STATS["editorial_gate_ai_calls"] = _AI_AUDIT_CALLS
    try:
        raw = core.b.openrouter(
            [
                {
                    "role": "system",
                    "content": (
                        "Ты независимый выпускающий редактор и фактчекер. "
                        "Не переписывай материал. Проверяй максимально строго. Только JSON."
                    ),
                },
                {"role": "user", "content": gate.ai_review_prompt(candidate, row)},
            ],
            max_tokens=500,
        )
        verdict = gate.normalize_ai_verdict(core.b.parse_obj(raw))
        if verdict is None:
            raise ValueError("invalid editorial verdict")
        return verdict
    except Exception as exc:
        core.b.STATS["editorial_gate_ai_fail"] += 1
        core.b.log(f"editorial AI review unavailable: {str(exc)[:240]}")
        return None


def _compact_audit(review, candidate=None):
    result = {
        "approved": bool(review.get("approved")),
        "title_matches_source": int(review.get("title_matches_source") or 0),
        "category_matches_story": int(review.get("category_matches_story") or 0),
        "facts_supported": bool(review.get("facts_supported")),
        "meaning_changed": bool(review.get("meaning_changed")),
        "mode": review.get("mode"),
        "issues": [str(value)[:180] for value in (review.get("issues") or [])[:10]],
    }
    if candidate and candidate.get("_editorial_reclass"):
        result["reclassified_from"], result["reclassified_to"] = candidate["_editorial_reclass"]
    return result


def _record_reject(review):
    core.b.STATS["editorial_gate_reject"] += 1
    issues = [str(value) for value in (review.get("issues") or [])]
    if (
        int(review.get("title_matches_source") or 0) < 90
        or any("title_" in value or "headline_" in value for value in issues)
    ):
        core.b.STATS["editorial_title_reject"] += 1
    if (
        int(review.get("category_matches_story") or 0) < 90
        or any(
            "category" in value
            or "mislabeled" in value
            or "foreign_story" in value
            for value in issues
        )
    ):
        core.b.STATS["editorial_category_reject"] += 1
    if review.get("meaning_changed") or any("modality" in value for value in issues):
        core.b.STATS["editorial_meaning_reject"] += 1


WEAK_EN = (
    " may ", " might ", " could ", " plans ", " planning ", " considering ",
    " expected ", " reportedly ", " alleged ", " claims ", " likely ",
)
WEAK_RU = (
    "может", "могут", "возможно", "вероятно", "планирует", "планируют",
    "рассматривает", "ожидается", "по данным", "как сообщается", "утверждает",
)
ATTRIBUTION_EN = (
    " says", " said", " according to", " report says", " report claims",
    " officials say", " zelensky says", " trump says", " putin says",
)
ATTRIBUTION_RU = (
    "заявил", "заявила", "заявили", "сообщил", "сообщила", "сообщили",
    "по словам", "по данным", "как утверждает", "как сообщает",
)


def _paired_translation_safe(translated, evidence):
    translated_low = " " + str(translated or "").lower() + " "
    evidence_low = " " + str(evidence or "").lower() + " "
    if any(marker in evidence_low for marker in WEAK_EN):
        if not any(marker in translated_low for marker in WEAK_RU):
            return False
    if any(marker in evidence_low for marker in ATTRIBUTION_EN):
        if not any(marker in translated_low for marker in ATTRIBUTION_RU):
            return False
    return True


def _grounded_translation_safe(candidate, row):
    if row.get("reject") is True:
        return False
    if gate.is_russian_text(
        str(candidate.get("title") or "") + " " + str(candidate.get("source_text") or "")
    ):
        return False
    if core.validate_evidence(row, candidate):
        return False

    title = str(row.get("title_ru") or "")
    title_ev = str(row.get("title_evidence") or "")
    body = row.get("body") if isinstance(row.get("body"), list) else []
    evidence = row.get("body_evidence") if isinstance(row.get("body_evidence"), list) else []
    if not title or len(body) < 2 or len(body) != len(evidence):
        return False
    if not _paired_translation_safe(title, title_ev):
        return False
    for paragraph, source_fragment in zip(body, evidence):
        if not _paired_translation_safe(paragraph, source_fragment):
            return False
    return True


def _review(candidate, row):
    deterministic = gate.deterministic_review(candidate, row)
    hard = [
        issue
        for issue in deterministic.get("issues", [])
        if not str(issue).startswith("title_category_weak:")
    ]
    if hard or int(deterministic.get("category_matches_story") or 0) < 70:
        deterministic["approved"] = False
        return deterministic

    deterministic_pass = (
        bool(deterministic.get("approved"))
        and int(deterministic.get("title_matches_source") or 0) >= 90
        and int(deterministic.get("category_matches_story") or 0) >= 90
        and deterministic.get("facts_supported") is True
        and deterministic.get("meaning_changed") is False
    )

    # An exact Russian extract contains no LLM paraphrase to audit. If every
    # deterministic invariant already passes, an external model adds latency
    # and failure risk without adding factual protection.
    if (
        row.get("editorial_mode") == "extractive_fallback"
        and deterministic.get("source_is_russian") is True
        and deterministic_pass
    ):
        deterministic["approved"] = True
        deterministic["requires_ai_review"] = False
        deterministic["mode"] = "deterministic+extractive"
        return deterministic

    if not deterministic.get("requires_ai_review"):
        deterministic["approved"] = deterministic_pass
        return deterministic

    independent = _independent_ai_review(candidate, row)
    if independent is None and _grounded_translation_safe(candidate, row):
        deterministic["approved"] = True
        deterministic["requires_ai_review"] = False
        deterministic["title_matches_source"] = max(90, int(deterministic.get("title_matches_source") or 0))
        deterministic["category_matches_story"] = max(90, int(deterministic.get("category_matches_story") or 0))
        deterministic["facts_supported"] = True
        deterministic["meaning_changed"] = False
        deterministic["mode"] = "deterministic+grounded_translation"
        deterministic.setdefault("issues", []).append("independent_ai_unavailable:grounded_translation")
        core.b.STATS["editorial_grounded_translation_fallback"] += 1
        return deterministic

    merged = gate.merge_reviews(deterministic, independent)
    merged["approved"] = (
        bool(merged.get("approved"))
        and int(merged.get("title_matches_source") or 0) >= 90
        and int(merged.get("category_matches_story") or 0) >= 90
        and merged.get("facts_supported") is True
        and merged.get("meaning_changed") is False
    )
    return merged


def _reconcile_category(candidate):
    old = str(candidate.get("category_key") or "")
    suggested = reconciler.suggest_category(candidate)

    if suggested is None:
        core.b.STATS["editorial_offtopic_reject"] += 1
        core.b.log("editorial category reconcile -> off-topic: " + candidate.get("title", "")[:90])
        return False

    if suggested not in core.b.CAT:
        core.b.log(f"editorial category reconcile unknown {suggested}: " + candidate.get("title", "")[:90])
        return False

    if suggested != old:
        candidate["_editorial_reclass"] = (old, suggested)
        candidate["category_key"] = suggested
        candidate["category"], candidate["footer"] = core.b.CAT[suggested]
        if candidate.get("topic_cluster"):
            candidate["topic_cluster"] = suggested + ":" + str(candidate["topic_cluster"]).split(":", 1)[-1]
        core.b.STATS["editorial_reclassified"] += 1
        core.b.log(f"editorial reclassify {old or '-'} -> {suggested}: " + candidate.get("title", "")[:90])
    return True


def _source_precheck(candidate):
    row = {
        "title_ru": prod._display_title(candidate),
        "body": [],
        "editorial_mode": "extractive_fallback",
    }
    review = gate.deterministic_review(candidate, row)
    bad = (
        int(review.get("category_matches_story") or 0) < 90
        or review.get("meaning_changed")
        or any(
            str(issue).startswith(("category_", "weather_mislabeled", "world_ru_without", "foreign_story", "headline_"))
            for issue in (review.get("issues") or [])
        )
    )
    if bad:
        review["approved"] = False
        _record_reject(review)
        AUDIT_BY_URL[candidate.get("url")] = _compact_audit(review, candidate)
        core.b.log(
            "editorial pre-gate reject: "
            + candidate.get("title", "")[:90]
            + " | "
            + "; ".join(str(value) for value in review.get("issues", [])[:6])
        )
        return False

    candidate["_editorial_prechecked"] = True
    return True


_original_collect = core.b.collect


def collect_reconciled(state):
    raw = _original_collect(state)
    result = []
    for candidate in raw:
        core.b.STATS["editorial_prechecked"] += 1
        if not _reconcile_category(candidate):
            continue
        if not _source_precheck(candidate):
            continue
        result.append(candidate)
    core.b.STATS["candidates"] = len(result)
    return result


core.b.collect = collect_reconciled


def ordered_semantic(candidates):
    local_keys = {"sakh", "sakh_chp", "sakh_quake"}
    local = [candidate for candidate in candidates if candidate.get("category_key") in local_keys]
    other = [candidate for candidate in candidates if candidate not in local]
    result = []

    if local:
        result.append(local[0])

    for key in ("world_ru", "ru_security", "ru_incident", "ru_pol", "ru_eco", "geo", "it"):
        result.extend(
            candidate
            for candidate in other
            if candidate.get("category_key") == key and candidate not in result
        )

    result.extend(candidate for candidate in local[1:] if candidate not in result)
    result.extend(candidate for candidate in other if candidate not in result)
    return result


core.b.ordered = ordered_semantic


_original_valid_post = core.b.valid_post


def valid_post_with_editorial_gate(candidate):
    core.b.STATS["editorial_gate_checked"] += 1

    if not candidate.get("_editorial_prechecked"):
        if not _reconcile_category(candidate) or not _source_precheck(candidate):
            return None

    row = _original_valid_post(candidate)
    if not row:
        return None

    review = _review(candidate, row)
    if review.get("approved"):
        core.b.STATS["editorial_gate_pass"] += 1
        row["editorial_gate"] = _compact_audit(review, candidate)
        AUDIT_BY_URL[candidate.get("url")] = row["editorial_gate"]
        return row

    _record_reject(review)
    core.b.log(
        "editorial gate reject: "
        + candidate.get("title", "")[:90]
        + " | "
        + "; ".join(str(value) for value in (review.get("issues") or [])[:6])
    )

    fallback = prod._extractive_fallback(candidate)
    if fallback:
        fallback_review = _review(candidate, fallback)
        if fallback_review.get("approved"):
            core.b.STATS["editorial_gate_fallback"] += 1
            core.b.STATS["editorial_gate_pass"] += 1
            fallback["editorial_gate"] = _compact_audit(fallback_review, candidate)
            AUDIT_BY_URL[candidate.get("url")] = fallback["editorial_gate"]
            core.b.log("editorial gate -> extractive fallback: " + candidate.get("title", "")[:90])
            return fallback

    AUDIT_BY_URL[candidate.get("url")] = _compact_audit(review, candidate)
    core.b.STATS["editorial_skip"] += 1
    return None


core.b.valid_post = valid_post_with_editorial_gate


_original_save_state = core.b.save_state


def save_state_with_editorial_audit(state):
    for post in state.get("last_posts", [])[-20:]:
        url = post.get("url")
        if url in AUDIT_BY_URL:
            post["editorial_gate"] = AUDIT_BY_URL[url]

    run = state.get("last_run") or {}
    run["version"] = VERSION
    run["editorial_gate"] = {
        "prechecked": int(core.b.STATS.get("editorial_prechecked", 0)),
        "checked": int(core.b.STATS.get("editorial_gate_checked", 0)),
        "passed": int(core.b.STATS.get("editorial_gate_pass", 0)),
        "rejected": int(core.b.STATS.get("editorial_gate_reject", 0)),
        "reclassified": int(core.b.STATS.get("editorial_reclassified", 0)),
        "offtopic_reject": int(core.b.STATS.get("editorial_offtopic_reject", 0)),
        "fallback": int(core.b.STATS.get("editorial_gate_fallback", 0)),
        "ai_calls": int(core.b.STATS.get("editorial_gate_ai_calls", 0)),
        "ai_fail": int(core.b.STATS.get("editorial_gate_ai_fail", 0)),
        "audited_urls": len(AUDIT_BY_URL),
    }
    run["stats"] = dict(core.b.STATS)
    state["last_run"] = run
    _original_save_state(state)


core.b.save_state = save_state_with_editorial_audit


def main():
    prod.main()


if __name__ == "__main__":
    main()
