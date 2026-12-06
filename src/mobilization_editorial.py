"""Prior-publication editorial delta for the reserve digest.

Only source-backed events enter the Telegram body. Diagnostics and dry runs
have no effect on the publication cursor.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape, unescape
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit, urlunsplit

VERSION = "mobilization-delta-v3"
REQUIRED = ("official", "practice")
COVERAGE_AGE = timedelta(minutes=45)
WINDOW = timedelta(hours=72)
CIVIL_LINK = "https://t.me/s/iditelesom_help"
OFFICIAL_LINK = "https://kremlin.ru/events/president/news"
RESERVE = re.compile(
    r"запасник|резервист|граждан\w*\s+(?:пребывающ\w*|находящ\w*)\s+в\s+запасе|"
    r"частичн\w*\s+мобилизац|массов\w*\s+мобилизац|об\s+объявлении\s+мобилизации|"
    r"(?:о|на)\s+военн\w*\s+сбор", re.I
)
ACTION = re.compile(
    r"повестк|вызов|вызва|предписан|военн\w*\s+сбор|воинск\w*\s+уч[её]т|"
    r"мобилизаци|реестр|ограничен|отсроч", re.I
)
PROPOSAL = re.compile(r"законопроект|проект\s+(?:указа|закона|постановления)|предложил|предлага|планирует", re.I)
QUESTION = re.compile(r"^\s*(?:как|куда|когда|можно\s+ли|что\s+делать|почему)\b|\?|вопросы\s+и\s+ответы", re.I)
NEGATED = re.compile(r"\bне\s+(?:объяв|принят|подпис|вступ|поступ|получ)|"
                     r"\bотсутств\w+|\bопроверг", re.I)
DIRECT_ACT = re.compile(r"\b(?:указ|постановление|федеральный закон|"
                        r"подписан\w*|вступ\w*\s+в\s+силу|объявлен\w*)\b", re.I)
OBSERVED = re.compile(r"получил|поступил|вручил|вызвал|рассыла|прислал|начал\w*\s+рассыл|выдали", re.I)


def clean(value):
    return " ".join(unescape(str(value or "")).split())


def instant(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (TypeError, ValueError):
        return None


def canonical_url(value):
    try:
        url = urlsplit(str(value or ""))
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.port is not None:
            return ""
        host = url.hostname.lower()
        if host not in {"kremlin.ru", "www.kremlin.ru", "publication.pravo.gov.ru", "sozd.duma.gov.ru", "t.me"}:
            return ""
        return urlunsplit(("https", host.removeprefix("www."), url.path.rstrip("/"), "", ""))
    except ValueError:
        return ""


def source_link(url, label):
    return f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'


def article_title(value, limit=240):
    title = clean(value)
    return title if len(title) <= limit else title[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def classify(row, now):
    """Return a directly attributable event, not an inferred legal effect."""
    url = canonical_url(row.get("url"))
    if not url:
        return None
    title = article_title(row.get("title"))
    timestamp = instant(row.get("event_at_utc") or row.get("published_utc"))
    if not title or timestamp is None or timestamp > now or now - timestamp > WINDOW:
        return None
    if QUESTION.search(title) or NEGATED.search(title):
        return None
    if row.get("group") == "civil_society" and re.fullmatch(r"https://t\.me/iditelesom_help/\d+", url):
        raw = clean(row.get("summary"))[:360]
        # The target, action and report must be stated, not inferred from a topic tag.
        if not RESERVE.search(title) or not ACTION.search(title) or not OBSERVED.search(title + " " + raw):
            return None
        if PROPOSAL.search(title):
            return None
        return {"key": url, "url": url, "at": timestamp.isoformat(), "title": title, "kind": "reported"}
    # Independently retrieved first-party article/document, not an aggregator,
    # legal reference fixture, search snippet or publication time of a repost.
    if row.get("group") != "official" or row.get("evidence_kind") != "verified_primary_document":
        return None
    if not re.fullmatch(r"https://(?:kremlin\.ru/(?:events/president/(?:news|transcripts)|acts/news)/\d+|"
                        r"publication\.pravo\.gov\.ru/document/\d+)", url, re.I):
        return None
    if not RESERVE.search(title) or not ACTION.search(title) or not DIRECT_ACT.search(title) or PROPOSAL.search(title):
        return None
    return {"key": url, "url": url, "at": timestamp.isoformat(), "title": title, "kind": "official"}


def last_publication(state, now):
    """Ignore old drafts, failed attempts, fake previews and future records."""
    items = [
        row for day in (state.get("slots") or {}).values() if isinstance(day, dict)
        for row in day.values() if isinstance(row, dict)
        and row.get("status") == "ok" and row.get("telegram_message_id")
        and (when := instant(row.get("published_at_utc"))) and when < now
    ]
    return max(items, key=lambda x: instant(x["published_at_utc"]), default={})


def sampled(entry, now):
    when = instant(entry.get("checked_at_utc"))
    return bool(when and timedelta(0) <= now - when <= COVERAGE_AGE
                and entry.get("state") == "reachable"
                and isinstance(entry.get("sampled"), int) and entry["sampled"] > 0)


def build(evidence, coverage, state, mode, now, local):
    prior = last_publication(state, now)
    cutoff = instant(prior.get("published_at_utc"))
    # On a cold start or a partial previous sample, inspect a bounded lookback
    # but label earlier evidence honestly. Suppress only events actually sent.
    previous = prior.get("editorial") or {}
    seen = previous.get("seen") or {}
    seen = {key: when for key, when in seen.items()
            if isinstance(key, str) and (ts := instant(when)) and now - WINDOW <= ts <= now}
    queued = set(previous.get("queued") or ())
    checked = {k: sampled(coverage.get(k) or {}, now) for k in REQUIRED}
    complete = bool(cutoff and all(checked.values()))
    unique = {}
    pending = False
    for row in evidence:
        event = classify(row, now)
        if event and event["key"] not in seen:
            at = instant(event["at"])
            if cutoff is None or at > cutoff or previous.get("status") == "incomplete" or event["key"] in queued:
                unique[event["key"]] = event
        elif (row.get("group") == "official" and row.get("evidence_kind") == "candidate_primary_document"
              and RESERVE.search(clean(row.get("title")))):
            # An ambiguous official item must not become an all-clear.
            pending = True
    complete = complete and not pending
    ranked = sorted(unique.values(), key=lambda e: (e["kind"] == "official", e["at"], e["key"]), reverse=True)
    official = next((e for e in ranked if e["kind"] == "official"), None)
    report = next((e for e in ranked if e["kind"] == "reported"), None)
    if official:
        status = "confirmed_change"
    elif complete:
        status = "no_confirmed_change"
    else:
        status = "incomplete"
    label = "УТРО" if mode == "morning" else "ВЕЧЕР"
    parts = [f"🇷🇺 <b>МОБИЛИЗАЦИЯ РФ · {label} · {local:%d.%m.%Y}</b>", "<b>Что изменилось для запасников</b>"]
    published = []

    def observation(event, label):
        at = instant(event["at"])
        local_at = at.astimezone(local.tzinfo)
        late = "Ранее опубликовано, найдено при этой проверке. " if cutoff and at <= cutoff else ""
        return f"{late}{local_at:%d.%m.%Y %H:%M}: «{escape(event['title'])}». {source_link(event['url'], label)}"

    if official:
        parts.append(observation(official, "Официальная публикация"))
        if re.search(r"сбор", official["title"], re.I):
            parts.append("Документ касается военных сборов. Сам по себе он не объявляет новую массовую мобилизацию.")
        elif re.search(r"об\s+объявлении\s+мобилизации", official["title"], re.I):
            parts.append("Охват и сроки нужно читать в самом документе. Заголовок не подтверждает, кого уже вызвали.")
        else:
            parts.append("Это официальное событие. Круг обязанных и вступление нормы в силу проверяются отдельно по тексту документа.")
        published.append(official)
        if not complete:
            parts.append("Проверка остальных источников неполная.")
    elif status == "no_confirmed_change":
        parts.append("С прошлого выпуска в проверенных источниках не нашли подтверждённых изменений для запасников.")
    else:
        gaps = []
        if not checked["official"]:
            gaps.append("официальные публикации")
        if not checked["practice"]:
            gaps.append("сообщения о практике")
        detail = (" Не удалось полностью проверить: " + ", ".join(gaps) + ".") if gaps else ""
        if pending:
            detail += " Есть официальный материал, дату или статус которого пока не удалось подтвердить."
        if cutoff is None:
            detail += " Нет предыдущего подтверждённого выпуска для сравнения."
        parts.append("Проверка неполная. Делать вывод, что изменений нет, рано." + detail)
    if report:
        parts += ["<b>Сигнал с места, независимо не подтверждён</b>",
                  observation(report, "Сообщение проекта «Идите лесом»"),
                  "Один источник не показывает, насколько распространена практика, и не подтверждает новую волну."]
        published.append(report)
    elif status == "no_confirmed_change":
        parts.append("Это вывод о новых фактах, а не прогноз вероятности новой волны.")
    links = []
    if checked["official"]:
        links.append(source_link(OFFICIAL_LINK, "Официальные публикации"))
    if checked["practice"]:
        links.append(source_link(CIVIL_LINK, "Сообщения о практике"))
    if links:
        parts.append("Проверено: " + " · ".join(links))
    risks = []
    if len(ranked) > len(published):
        # Overflow is diagnostic, not silently counted as seen.
        risks.append("additional_candidates")
    seen.update({e["key"]: e["at"] for e in published})
    body = "\n\n".join(parts)
    record = {"version": VERSION, "status": status, "complete": complete, "checked": checked,
              "prior_message_id": prior.get("telegram_message_id"),
              "source_urls": [e["url"] for e in published], "seen": seen,
              "queued": [e["key"] for e in ranked if e not in published][:24],
              "diagnostics": risks,
              "body_sha256": sha256(body.encode()).hexdigest()}
    return body, record


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.text = []

    def handle_data(self, data):
        self.text.append(data)
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.urls.append(dict(attrs).get("href"))


def visible_text(body):
    parsed = _Links()
    parsed.feed(body)
    return "".join(parsed.text)


def validate(body, record):
    parsed = _Links()
    parsed.feed(body)
    issues = []
    if len(body.encode("utf-16-le")) // 2 > 4000 or "<b>Что изменилось для запасников</b>" not in body:
        issues.append("invalid_reader_layout")
    if any(not canonical_url(url) or url != canonical_url(url) for url in parsed.urls):
        issues.append("untrusted_source_link")
    if not set(record["source_urls"]).issubset(parsed.urls):
        issues.append("missing_evidence_link")
    if record["status"] == "no_confirmed_change" and not record["complete"]:
        issues.append("false_no_change")
    if record["status"] == "confirmed_change" and not any(
        urlsplit(url).hostname in {"kremlin.ru", "publication.pravo.gov.ru"}
        for url in record["source_urls"]
    ):
        issues.append("confirmation_without_source")
    if record["body_sha256"] != sha256(body.encode()).hexdigest():
        issues.append("body_changed_after_check")
    return issues
