"""Prior-publication editorial delta for the reserve digest.

Only source-backed events enter the Telegram body. Diagnostics and dry runs
have no effect on the publication cursor.
"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html import escape, unescape
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit, urlunsplit

# Keep the release-family id for monitor compatibility; body revision is separate.
VERSION = "mobilization-delta-v3"
FORMAT = "analysis-v1"
REPORT_LOOKBACK = timedelta(days=7)
COLLECTION_LOOKBACK = timedelta(days=7)
MOBILIZATION_LAW = ("https://www.consultant.ru/document/cons_doc_LAW_13454/d3ebcd75ea7e860fa6718349b0f6ef1705dc1634/")
TRAINING_LAW = ("https://www.consultant.ru/document/cons_doc_LAW_18260/46a62e80008a2252e3909ac323a3a96944b3f4ac/")
TRAINING_2026 = "https://publication.pravo.gov.ru/document/0001202512080052"
BILL_CARD = "https://sozd.duma.gov.ru/bill/1322096-8"
TULA_CASE = "https://t.me/iditelesom_help/8373"
TULA_CASE_DATE = "2026-11-30"  # date in the account, not date of publication
REFERENCE_URLS = frozenset((MOBILIZATION_LAW, TRAINING_LAW, TRAINING_2026, BILL_CARD))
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
    r"повестк|вызов|вызва|предписан|уведомлен|военн\w*\s+сбор|воинск\w*\s+уч[её]т|"
    r"мобилизаци|реестр|ограничен|отсроч", re.I
)
PROPOSAL = re.compile(r"законопроект|проект\s+(?:указа|закона|постановления)|предложил|предлага|планирует", re.I)
QUESTION = re.compile(r"^\s*(?:как|куда|когда|можно\s+ли|что\s+делать|почему)\b|\?|вопросы\s+и\s+ответы", re.I)
NEGATED = re.compile(r"\bне\s+(?:объяв|принят|подпис|вступ|поступ|получ)|"
                     r"\bотсутств\w+|\bопроверг", re.I)
DIRECT_ACT = re.compile(r"\b(?:указ|постановление|федеральный закон|"
                        r"подписан\w*|вступ\w*\s+в\s+силу|объявлен\w*)\b", re.I)
OBSERVED = re.compile(r"получил|поступил|вручил|вызвал|рассыла|прислал|приходят|пришл[ои]|начал\w*\s+рассыл|выдал", re.I)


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
    if value in REFERENCE_URLS:
        return value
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


def topic_for(text):
    if re.search(r"ограничен|временн\w+\s+мер|реестр.*уведомлен", text, re.I):
        return "notice"
    if re.search(r"об\s+объявлении\s+мобилизации|призыв\w*\s+по\s+мобилизации", text, re.I):
        return "mobilization"
    if re.search(r"военн\w*\s+сбор", text, re.I):
        return "training"
    if re.search(r"уточнен\w*\s+(?:данн|сведен)|воинск\w*\s+уч[её]т", text, re.I):
        return "records"
    return "scope"


def classify(row, now):
    """Return a directly attributable event, not an inferred legal effect."""
    url = canonical_url(row.get("url"))
    if not url:
        return None
    title = article_title(row.get("title"))
    timestamp = instant(row.get("event_at_utc") or row.get("published_utc"))
    if not title or timestamp is None or timestamp > now or now - timestamp > COLLECTION_LOOKBACK:
        return None
    if row.get("group") == "civil_society" and re.fullmatch(r"https://t\.me/iditelesom_help/\d+", url):
        raw = clean(row.get("summary"))[:650]
        # An observation can have a question as its second sentence. Never
        # convert a Q&A-only headline, a forecast, or a call to action to news.
        head = re.split(r"(?<=[.!?])\s+", title, maxsplit=1)[0].strip()
        if QUESTION.search(head) or NEGATED.search(head) or PROPOSAL.search(head):
            return None
        if not RESERVE.search(head) or not ACTION.search(head) or not OBSERVED.search(head + " " + raw):
            return None
        return {"key": url, "url": url, "at": timestamp.isoformat(), "title": head,
                "kind": "reported", "topic": topic_for(head + " " + raw[:260])}
    if QUESTION.search(title) or NEGATED.search(title) or now - timestamp > WINDOW:
        return None
    # Independently retrieved first-party article/document, not an aggregator,
    # legal reference fixture, search snippet or publication time of a repost.
    if row.get("group") != "official" or row.get("evidence_kind") != "verified_primary_document":
        return None
    if not re.fullmatch(r"https://(?:kremlin\.ru/(?:events/president/(?:news|transcripts)|acts/news)/\d+|"
                        r"publication\.pravo\.gov\.ru/document/\d+)", url, re.I):
        return None
    if not RESERVE.search(title) or not ACTION.search(title) or not DIRECT_ACT.search(title) or PROPOSAL.search(title):
        return None
    return {"key": url, "url": url, "at": timestamp.isoformat(), "title": title,
            "kind": "official", "topic": topic_for(title)}


def carry_valid(event, now):
    if not isinstance(event, dict) or event.get("kind") not in {"official", "reported"}:
        return False
    if not event.get("title") or not event.get("key") or canonical_url(event.get("url")) != event.get("url"):
        return False
    at = instant(event.get("at"))
    return bool(at and timedelta(0) <= now - at <= REPORT_LOOKBACK)


def analysis(topic, has_event, local, mode, evidence, allow_case):
    """One bounded takeaway plus evidence that would actually change the verdict."""
    if not has_event and allow_case and 0 <= (local.date() - date.fromisoformat(TULA_CASE_DATE)).days <= 7:
        return (
            "Для сравнения, 30 ноября: по сообщению проекта «Идите лесом», запасник из Тульской области получил уведомление об ограничениях, "
            "но банк всё же выдал ему заём. Это один независимо не подтверждённый случай, не свидетельство об отмене ограничений.",
            "Для пересмотра оценки надо отличать уведомление, решение об ограничении и фактическое исполнение. Один случай не показывает масштаб.",
            ((TULA_CASE, "Сообщение проекта о случае 30.11"),),
        )
    if topic == "notice":
        return (
            "Уведомление, решение об ограничении и его фактическое исполнение — разные вещи. "
            "Даже подтверждённое исполнение говорит прежде всего об администрировании воинского учёта, а не о начале мобилизации.",
            "Значимым сдвигом будут подтверждённые решения и их исполнение в нескольких независимых случаях, а не число пересланных уведомлений.",
            (),
        )
    if topic == "records":
        return (
            "Вызов для уточнения данных говорит о работе воинского учёта. Из него нельзя сделать вывод, что запасников начали призывать по мобилизации.",
            "Оценку изменят документы с другой целью вызова и независимое подтверждение того, что по ним начали действовать.",
            (),
        )
    if topic == "mobilization":
        return (
            "Если опубликован акт об объявлении мобилизации, это прямой сигнал. Для запасника конкретные последствия зависят от охвата и сроков в самом акте; заголовок не подтверждает, кого уже вызвали.",
            "В первую очередь проверяем текст решения и отдельно — подтверждённую практику его исполнения.",
            ((MOBILIZATION_LAW, "31-ФЗ, ст. 4"),),
        )
    if topic == "training" or (not has_event and local.year == 2026 and local.month == 12 and local.day >= 24):
        return (
            "Военные сборы — отдельное основание для вызова запасников. Сам по себе документ о сборах не объявляет новую массовую мобилизацию.",
            "Для оценки важна цель вызова и подтверждённая практика географически независимых источников, а не само слово «повестка».",
            ((TRAINING_LAW, "53-ФЗ, ст. 54"),),
        )
    if not has_event and local.year == 2026 and local.month == 12 and local.day <= 23 and mode == "morning":
        return (
            "Указ №892 от 8 декабря 2025 года предусматривал сборы именно на 2026 год. "
            "Это исходная точка для сравнения с новым актом, а не новость дня и не объявление мобилизации.",
            "Для пересмотра оценки нужен новый документ с конкретной целью вызова или независимо подтверждённая практика вызовов именно по мобилизации.",
            ((TRAINING_2026, "Указ №892 от 08.12.2025"),),
        )
    has_docket = any(r.get("legal_role") == "first_reading_baseline"
                     and "1322096-8" in str(r.get("url")) for r in evidence)
    if (not has_event and has_docket and mode == "evening"
            and 0 <= (local.date() - date(2026, 10, 27)).days <= 45):
        return (
            "Из известной редакции проекта №1322096-8 следует, что речь шла об ответственности за неисполнение решений региональных властей, а не о вызове людей из запаса. Первое чтение 27 октября не вводит новые обязанности.",
            "Отдельно проверяем дальнейшую стадию проекта и практику. Даже принятие этой нормы само по себе не будет решением о новой волне.",
            ((BILL_CARD, "Карточка проекта №1322096-8"),),
        )
    return (
        "Вызовы для сверки данных, сборы и призыв по мобилизации нельзя складывать в один счётчик. Для запасника важна конкретная цель вызова, для общей оценки — повторяемость подтверждённых случаев.",
        "Новый правовой акт или независимо подтверждённые вызовы именно по мобилизации изменят оценку. Частота публикаций сама по себе её не меняет.",
        ((MOBILIZATION_LAW, "31-ФЗ, ст. 4"), (TRAINING_LAW, "53-ФЗ, ст. 54")),
    )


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
    previous = prior.get("editorial") or {}
    seen = previous.get("seen") or {}
    seen = {key: when for key, when in seen.items()
            if isinstance(key, str) and (ts := instant(when)) and now - REPORT_LOOKBACK <= ts <= now}
    queued = set(previous.get("queued") or ())
    checked = {k: sampled(coverage.get(k) or {}, now) for k in REQUIRED}
    # "Confirmed change" describes the finding, not the reach of every feed.
    # Reopen only the unavailable source's bounded window when it recovers.
    previous_checked = previous.get("checked")
    recovered = {
        axis for axis in REQUIRED if checked[axis] and (
            (isinstance(previous_checked, dict) and previous_checked.get(axis) is False)
            or (not isinstance(previous_checked, dict) and previous.get("status") == "incomplete")
        )
    }
    complete = bool(cutoff and all(checked.values()))
    unique, recent = {}, {}
    pending = False
    for event in previous.get("recent") or ():
        if carry_valid(event, now):
            recent[event["key"]] = event
    for row in evidence:
        event = classify(row, now)
        if event:
            recent[event["key"]] = event
            at = instant(event["at"])
            still_fresh = now - at <= WINDOW
            axis = "official" if event["kind"] == "official" else "practice"
            if event["key"] not in seen and still_fresh and (
                cutoff is None or at > cutoff or axis in recovered or event["key"] in queued
            ):
                unique[event["key"]] = event
        elif (row.get("group") == "official" and row.get("evidence_kind") == "candidate_primary_document"
              and RESERVE.search(clean(row.get("title")))):
            pending = True
    complete = complete and not pending
    ranked = sorted(unique.values(), key=lambda e: (e["kind"] == "official", e["at"], e["key"]), reverse=True)
    history = sorted(recent.values(), key=lambda e: (e["at"], e["key"]), reverse=True)[:12]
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

    def observation(event, label, background=False):
        at = instant(event["at"])
        local_at = at.astimezone(local.tzinfo)
        late = "Ранее опубликовано, найдено при этой проверке. " if not background and cutoff and at <= cutoff else ""
        return f"{late}{local_at:%d.%m.%Y %H:%M}: «{escape(event['title'])}». {source_link(event['url'], label)}"

    if official:
        parts.append(observation(official, "Официальная публикация"))
        published.append(official)
    elif report:
        parts.append("Есть сообщение о практике, но не подтверждение новой мобилизации.")
    elif status == "no_confirmed_change":
        parts.append("С прошлого выпуска в проверенных источниках не нашли подтверждённых изменений для запасников.")
    else:
        # Incomplete verification is metadata, not the only content of the digest.
        parts.append("Нового подтверждённого изменения для запасников эта проверка не установила.")
    if report:
        parts += ["<b>Сигнал с места, независимо не подтверждён</b>",
                  observation(report, "Сообщение проекта «Идите лесом»")]
        published.append(report)
    perspective = official or report
    if not perspective:
        background = next((e for e in history if e["key"] != previous.get("background_key")), None)
        if background:
            background_label = "Официальная публикация" if background["kind"] == "official" else "Сообщение проекта, независимо не подтверждено"
            parts += ["<b>За неделю · не новое событие</b>", observation(background, background_label, background=True)]
            perspective = background
    else:
        background = None

    text, watch, references = analysis((perspective or {}).get("topic"), bool(perspective), local, mode, evidence,
                                       TULA_CASE not in seen and not previous.get("dated_case_used"))
    source_urls = [e["url"] for e in published]
    if background:
        source_urls.append(background["url"])
    if references:
        text += " " + " · ".join(source_link(url, label) for url, label in references)
        source_urls.extend(url for url, _ in references)
    if report and not official:
        text += " По одному источнику масштаб не определить."
    parts += ["<b>Что это значит</b>", text, "<b>Что изменит оценку</b>", watch]
    if not complete:
        gaps = []
        if not checked["official"]:
            gaps.append("официальная лента")
        if not checked["practice"]:
            gaps.append("лента сообщений о практике")
        if pending:
            gaps.append("есть официальный материал с неясной датой или статусом")
        if cutoff is None:
            gaps.append("нет предыдущего выпуска для сравнения")
        if gaps:
            parts.append("Проверка неполная: " + "; ".join(gaps) + ".")
    links = []
    if checked["official"]:
        links.append(source_link(OFFICIAL_LINK, "Официальные публикации"))
    if checked["practice"]:
        links.append(source_link(CIVIL_LINK, "Сообщения о практике"))
    if links:
        parts.append("Проверено: " + " · ".join(links))
    risks = ["additional_candidates"] if len(ranked) > len(published) else []
    seen.update({e["key"]: e["at"] for e in published})
    body = "\n\n".join(parts)
    record = {"version": VERSION, "format": FORMAT, "status": status, "complete": complete, "checked": checked,
              "prior_message_id": prior.get("telegram_message_id"),
              "source_urls": list(dict.fromkeys(source_urls)), "event_urls": [e["url"] for e in published],
              "seen": seen, "recent": history,
              "dated_case_used": TULA_CASE in source_urls or bool(previous.get("dated_case_used")),
              "background_key": background["key"] if background else previous.get("background_key"),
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
    if ("<b>Что это значит</b>" not in body or "<b>Что изменит оценку</b>" not in body
            or not record.get("source_urls")):
        issues.append("digest_missing_substantive_analysis")
    if any(not canonical_url(url) or url != canonical_url(url) for url in parsed.urls):
        issues.append("untrusted_source_link")
    if not set(record["source_urls"]).issubset(parsed.urls):
        issues.append("missing_evidence_link")
    if record["status"] == "no_confirmed_change" and not record["complete"]:
        issues.append("false_no_change")
    if record["status"] == "confirmed_change" and not any(
        urlsplit(url).hostname in {"kremlin.ru", "publication.pravo.gov.ru"}
        for url in record.get("event_urls", ())
    ):
        issues.append("confirmation_without_source")
    if record["body_sha256"] != sha256(body.encode()).hexdigest():
        issues.append("body_changed_after_check")
    return issues
