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
    r"запасник|резервист|мобилизационн\w*\s+(?:предписан|людск\w*\s+резерв)|(?:в|из)\s+запас[ае]|граждан\w*,?\s+(?:пребывающ\w*|находящ\w*)\s+в\s+запасе|"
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
        if host not in {"kremlin.ru", "www.kremlin.ru", "publication.pravo.gov.ru", "sozd.duma.gov.ru", "t.me", "nevod.info", "ysia.ru", "consultant.ru", "www.consultant.ru", "garant.ru", "www.garant.ru"} | POL_MEDIA_HOSTS:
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
    if re.search(r"мобилизационн\w*\s+предписан", text, re.I):
        return "mobilization_notice"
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
    kind = row.get("evidence_kind")
    host = urlsplit(url).hostname
    if kind in {"verified_regional_report", "verified_regional_media", "verified_legal_review"}:
        raw = clean(row.get("summary"))
        evidence_text = title + " " + raw
        if QUESTION.search(title) or PROPOSAL.search(title) or NEGATED.search(title):
            return None
        topic = topic_for(evidence_text)
        context_only = False
        if kind == "verified_regional_report" and host == "nevod.info" and re.fullmatch(r"/event/\d+", urlsplit(url).path):
            if not (ACTION.search(evidence_text) and (RESERVE.search(evidence_text) or topic in {"records", "notice"})):
                return None
            # No reserve inference from the age of a person or the word "повестка".
            context_only = not bool(RESERVE.search(evidence_text))
            label = "Невод (сообщение, не официальный акт)"
            source_axis = "regional_reports"
        elif kind == "verified_regional_media" and host == "ysia.ru" and RESERVE.search(evidence_text):
            label = "ЯСИА (региональная публикация)"
            topic, source_axis = "recruitment", "regional"
        elif kind == "verified_legal_review" and host == "consultant.ru" and re.fullmatch(r"/law/hotdocs/\d+\.html",urlsplit(url).path):
            if not RESERVE.search(evidence_text):
                return None  # ordinary conscription or active service alone is not reserve policy
            label, topic, source_axis = "КонсультантПлюс (обзор, не официальная публикация)", "legal_review", "legal"
        else:
            return None
        origin = canonical_url(row.get("origin_url"))
        # One Telegram roundup can contain several distinct cases. Keep the
        # article identity; an origin URL is provenance, not a case identifier.
        return {"key":url,"origin_url":origin,"url":url,"at":timestamp.isoformat(),"title":title,"kind":"reported",
                "topic":topic,"label":label,"axis":source_axis,"date_precision":row.get("date_precision"),
                "date_role":"report","context_only":context_only}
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
    if not (RESERVE.search(title) or DIRECT_DECLARATION.search(title)) or not ACTION.search(title) or not (DIRECT_ACT.search(title) or DIRECT_DECLARATION.search(title)) or PROPOSAL.search(title):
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


def analysis(topic, has_event, local, allow_case):
    """One bounded takeaway plus evidence that would actually change the verdict."""
    if not has_event and allow_case and 0 <= (local.date() - date.fromisoformat(TULA_CASE_DATE)).days <= 7:
        return (
            "Для сравнения, 30 ноября: по сообщению проекта «Идите лесом», запасник из Тульской области получил уведомление об ограничениях, "
            "но банк всё же выдал ему заём. Это один независимо не подтверждённый случай, не свидетельство об отмене ограничений.",
            "Для пересмотра оценки надо отличать уведомление, решение об ограничении и фактическое исполнение. Один случай не показывает масштаб.",
            ((TULA_CASE, "Сообщение проекта о случае 30.11"),),
        )
    if not has_event:
        return "", "", ()
    if topic == "mobilization_notice":
        return ("Мобилизационное предписание и повестка с конкретной целью вызова — разные документы. Сообщение о предписании важно для запаса, но не подтверждает объявление мобилизации или уже состоявшийся призыв.",
                "Оценку изменят проверенный текст решения и подтверждённые случаи вызова именно по мобилизации, а не для уточнения данных.", ())
    if topic == "recruitment":
        return ("Региональный набор в резерв и обязательный призыв по мобилизации — разные механизмы. Публикация о наборе не подтверждает принудительный вызов.",
                "Изменение оценки требует подтверждённого решения о мобилизации или документированной практики именно обязательного вызова.", ())
    if topic == "legal_review":
        return ("Правовой обзор указывает на изменение правил отдельных категорий. Необходимо отличать дату акта, вступление в силу и реальное применение; обзор сам по себе не объявляет мобилизацию.",
                "Важны опубликованный текст акта, конкретные адресаты и дата его действия.", ())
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
    if topic == "training":
        return (
            "Военные сборы — отдельное основание для вызова запасников. Сам по себе документ о сборах не объявляет новую массовую мобилизацию.",
            "Для оценки важна цель вызова и подтверждённая практика географически независимых источников, а не само слово «повестка».",
            ((TRAINING_LAW, "53-ФЗ, ст. 54"),),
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


SCALE = {
    "green": "🟢 Зелёный · в проверенной выборке нет усиления",
    "yellow": "🟡 Жёлтый · есть отдельные сигналы",
    "orange": "🟠 Оранжевый · подтверждены новые меры для запаса",
    "red": "🔴 Красный · опубликовано прямое решение о мобилизации",
    "gray": "⚪ Серый · данных недостаточно для оценки",
}
SCALE_ORDER = {"green": 0, "yellow": 1, "orange": 2, "red": 3}
SCALE_NOTE = "🟢 без усиления · 🟡 отдельные сигналы · 🟠 новые меры · 🔴 прямое решение · ⚪ недостаточно данных"
DIRECT_DECLARATION = re.compile(
    r"^(?:(?:подписан\s+)?указ(?:\s+президента(?:\s+(?:россии|российской федерации))?)?"
    r"(?:\s+от\s+\d{2}\.\d{2}\.\d{4}(?:\s+[№N]\s*\d+)?)?[:\s«\"]+)?"
    r"[«\"]?об\s+объявлении\s+(?:общей|частичной)\s+мобилизации\b", re.I
)
DIRECT_RESERVE_MEASURE = re.compile(
    r"^\s*(?:указ|постановление|федеральный закон)\b.{0,185}"
    r"(?:об\s+установлении|о\s+введении|о\s+расширении).{0,80}"
    r"(?:дополнительн\w*|нов\w*|временн\w*)\s+(?:ограничени\w*|обязанност\w*|мер\w*)", re.I
)
POL_COUNTRY = re.compile(
    r"украин|донбасс|днр|лнр|донецк|луганск|\bсво\b|специальн\w* военн\w* операц|russia.{0,35}ukraine|ukrain", re.I)
POL_PROCESS = re.compile(
    r"переговор|перемири|прекращени\w* огня|мирн\w* (?:соглашени|урегулирован|план)|"
    r"территориальн\w* (?:уступк|вопрос|услови)|услови\w* мира|цел\w* сво|"
    r"цел\w* специальн\w* военн\w* операц|ceasefire|peace talk|peace deal|"
    r"territorial concession|peace plan|territorial demand|"
    r"заявил\w* о (?:достижени\w* цел\w*|контроле над донбасс\w*|взятии под контроль всего донбасс\w*)", re.I)
TARGETED = re.compile(r"сводка о (?:боях|наступлении)|боев\w* сводк|"
                      r"где атакован|координат|направлени\w* удара", re.I)
POL_MEDIA_HOSTS = frozenset(("interfax.ru", "www.interfax.ru", "bbc.com", "www.bbc.com",
                            "bbc.co.uk", "www.bbc.co.uk", "www.theguardian.com", "theguardian.com"))
POL_MEDIA_NAMES = {"interfax.ru": "Интерфакс", "bbc.com": "BBC", "bbc.co.uk": "BBC",
                   "theguardian.com": "The Guardian"}


def politics_relevant(title, summary=""):
    title = clean(title)
    # Require the diplomatic subject in the headline, not just a mention in boilerplate.
    return bool(title and POL_PROCESS.search(title) and (POL_COUNTRY.search(title)
                or POL_COUNTRY.search(clean(summary)[:340])) and not TARGETED.search(title))


def politics_item(row, now):
    url = canonical_url(row.get("url"))
    title = article_title(row.get("title"), 195)
    at = instant(row.get("published_utc"))
    if not url or not at or not timedelta(0) <= now - at <= WINDOW:
        return None
    if not politics_relevant(title, row.get("summary")):
        return None
    host = urlsplit(url).hostname
    if row.get("group") == "politics" and row.get("evidence_kind") == "direct_political_feed" and host in POL_MEDIA_NAMES:
        source = POL_MEDIA_NAMES[host]
    elif row.get("group") == "official" and row.get("evidence_kind") == "verified_primary_document" and host == "kremlin.ru":
        source = "Сайт Президента РФ"
    else:
        return None
    if re.search(r"соглашение|перемирие|прекращение огня|ceasefire|peace deal", title, re.I):
        why = ("Подтверждённое и соблюдаемое соглашение может уменьшить кадровое давление. "
               "Само сообщение о переговорах или условиях не меняет обязанностей запасников.")
    elif re.search(r"посредник|посредничеств|mediat", title, re.I):
        why = ("Это заявление о том, кто может вести переговоры, а не объявление договорённости. "
               "Для оценки потребности в пополнении важнее, согласованы ли условия и выполняются ли они.")
    elif re.search(r"донбасс|донецк|луганск|уступк|territorial|цел\w* сво|цел\w* специальн", title, re.I):
        why = ("Заявления о территории, уступках или целях важны для переговоров, но не показывают, "
               "насколько изменилась потребность в пополнении. Самостоятельно цвет не меняют.")
    else:
        why = ("Переговоры могут изменить сценарий, но пока не показывают, что изменилась потребность "
               "в людях. Для цвета нужны подтверждённые меры или практика в отношении запаса.")
    return {"at": at.isoformat(), "title": title, "url": url, "source": source, "why": why}


def signal_grade(event):
    title = event["title"]
    if event.get("context_only"):
        return None
    if event["kind"] == "official":
        if DIRECT_DECLARATION.search(title):
            return "red"
        if DIRECT_RESERVE_MEASURE.search(title) and RESERVE.search(title):
            return "orange"
        if event.get("topic") == "training" and re.search(r"сбор\w* в 20\d{2} году", title, re.I):
            return None  # normal annual authorization is not an escalation signal
    return "yellow"


def assessed_state(events, complete, state, previous, now, local):
    candidates = [e for e in events if carry_valid(e, now)]
    last = previous.get("assessment") or {}
    old_basis = last.get("basis")
    if carry_valid(old_basis, now):
        candidates.append(old_basis)
    # Finite, dated observation from the public source; never evidence of
    # a confirmed nationwide policy or a fresh incident after the window.
    age = (local.date() - date.fromisoformat(TULA_CASE_DATE)).days
    if 0 <= age <= 7:
        case_time = datetime.combine(date.fromisoformat(TULA_CASE_DATE), local.timetz().replace(hour=0, minute=0, second=0, microsecond=0))
        candidates.append({"key": TULA_CASE, "url": TULA_CASE, "at": case_time.isoformat(),
                           "title": "Сообщение о том, что уведомление об ограничениях не совпало с их исполнением",
                           "kind": "reported", "topic": "notice"})
    basis = max((e for e in candidates if signal_grade(e)),
                key=lambda e: (SCALE_ORDER[signal_grade(e)], instant(e["at"])), default=None)

    days = {local.date()} if complete else set()
    for rows in (state.get("slots") or {}).values():
        if not isinstance(rows, dict):
            continue
        for slot in rows.values():
            if not isinstance(slot, dict) or slot.get("status") != "ok" or not slot.get("telegram_message_id"):
                continue
            at = instant(slot.get("published_at_utc"))
            if not at or not timedelta(0) <= now - at <= REPORT_LOOKBACK:
                continue
            if (slot.get("editorial") or {}).get("complete") is True:
                days.add(at.astimezone(local.tzinfo).date())

    if basis:
        level = signal_grade(basis)
        if level == "red":
            reason = "В открытом официальном источнике опубликован акт об объявлении мобилизации. Это не подтверждает, кто уже получил вызов."
        elif level == "orange":
            reason = "Опубликован документ о новых мерах для запаса. Это существенное изменение, но не само объявление мобилизации."
        elif basis["kind"] == "reported":
            reason = "Есть отдельные сообщения, но они не подтверждают масштаб или начало новой волны."
        else:
            reason = "Есть отдельный официальный факт. Он не подтверждает ни новую волну, ни массовое усиление."
    elif complete and len(days) >= 3 and last.get("level") not in {"red", "orange"}:
        level = "green"
        reason = "По проверенным источникам за неделю не выявили усиливающих сигналов. Это не нулевой риск и не вывод по каждому региону."
    else:
        level = "gray"
        reason = ("Нет достаточного охвата или независимой опоры для оценки. Отсутствие свежего подтверждения не означает снижения риска."
                  if last.get("level") not in {"orange", "red"} else
                  "Прошлый сильный сигнал вышел за пределы недельной выборки. Это не подтверждает отмену мер или снижение риска.")
    old = last.get("level")
    change = ""
    if old in SCALE_ORDER and level in SCALE_ORDER:
        if SCALE_ORDER[level] > SCALE_ORDER[old]:
            change = "Выше прошлого выпуска."
        elif SCALE_ORDER[level] < SCALE_ORDER[old] and complete:
            change = "В недельной выборке уровень ниже прошлого выпуска; это не подтверждает отмену действий."
        elif level == old:
            change = "Уровень без изменений."
    return {"level": level, "basis": basis, "checked_days": len(days),
            "coverage_complete": complete, "reason": reason, "change": change}

def build(evidence, coverage, state, mode, now, local):
    prior = last_publication(state, now)
    cutoff = instant(prior.get("published_at_utc"))
    previous = prior.get("editorial") or {}
    seen = previous.get("seen") or {}
    seen = {key: when for key, when in seen.items()
            if isinstance(key, str) and (ts := instant(when)) and now - REPORT_LOOKBACK <= ts <= now}
    queued = set(previous.get("queued") or ())
    extra_axes = ("regional", "regional_reports", "legal")
    checked = {k: sampled(coverage.get(k) or {}, now) for k in REQUIRED}
    extra_checked = {k: sampled(coverage.get(k) or {}, now) for k in extra_axes if k in coverage}
    # "Confirmed change" describes the finding, not the reach of every feed.
    # Reopen only the unavailable source's bounded window when it recovers.
    previous_checked = previous.get("checked")
    recovered = {
        axis for axis in REQUIRED if checked[axis] and (
            (isinstance(previous_checked, dict) and previous_checked.get(axis) is False)
            or (not isinstance(previous_checked, dict) and previous.get("status") == "incomplete")
        )
    }
    recovered.update(k for k, ok in extra_checked.items() if ok and not (previous.get("extra_checked") or {}).get(k))
    complete = bool(cutoff and all(checked.values()) and all(extra_checked.values()))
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
            axis = event.get("axis") or ("official" if event["kind"] == "official" else "practice")
            if event["key"] not in seen and still_fresh and (
                cutoff is None or at > cutoff or axis in recovered or event["key"] in queued
                or (event.get("date_precision") == "day" and at.date() >= cutoff.astimezone(local.tzinfo).date())
            ):
                unique[event["key"]] = event
        elif (row.get("group") == "official" and row.get("evidence_kind") == "candidate_primary_document"
              and RESERVE.search(clean(row.get("title")))):
            pending = True
    complete = complete and not pending
    ranked = sorted(unique.values(), key=lambda e: (e["kind"] == "official", not e.get("context_only"), e.get("topic") == "mobilization_notice", e["at"], e["key"]), reverse=True)
    history = sorted(recent.values(), key=lambda e: (e["at"], e["key"]), reverse=True)[:12]
    assessment = assessed_state(recent.values(), complete, state, previous, now, local)
    politics_candidates = [item for row in evidence if (item := politics_item(row, now))]
    # An article already used in a published slot is not new just because the
    # feed still returns it. Do not lose genuinely new items found late.
    politics_seen = {
        canonical_url((slot.get("editorial") or {}).get("politics_source_url"))
        for slots in (state.get("slots") or {}).values() if isinstance(slots, dict)
        for slot in slots.values()
        if isinstance(slot, dict) and slot.get("status") == "ok" and slot.get("telegram_message_id")
        and (when := instant(slot.get("published_at_utc"))) and when < now
    }
    politics = max((item for item in politics_candidates if item["url"] not in politics_seen),
                   key=lambda x: instant(x["at"]), default=None)
    official = next((e for e in ranked if e["kind"] == "official"), None)
    report = next((e for e in ranked if e["kind"] == "reported"), None)
    # Distinct regional and legal indicators need not wait for the next edition.
    # Still bound the length, and never mark undisplayed events as published.
    additional = next((e for e in ranked if e is not report and e["kind"] == "reported"
                       and e.get("axis") and (report is None or (e.get("axis") != report.get("axis")
                           and e.get("origin_url") != report.get("url")
                           and report.get("origin_url") != e.get("url")))), None)
    if official:
        status = "confirmed_change"
    elif complete:
        status = "no_confirmed_change"
    else:
        status = "incomplete"
    label = "УТРО" if mode == "morning" else "ВЕЧЕР"
    parts = [f"🇷🇺 <b>МОБИЛИЗАЦИЯ РФ · {label} · {local:%d.%m.%Y}</b>"]
    risk_line = assessment["reason"]
    if (assessment["level"] == "gray" and not checked["official"]
            and (previous.get("assessment") or {}).get("level") not in {"orange", "red"}):
        risk_line = "Не удалось проверить ленту Кремля. По остальным данным нельзя оценить общую обстановку."
    sources = []
    basis = assessment["basis"]
    if basis:
        as_of = instant(basis["at"]).astimezone(local.tzinfo)
        # Reuse the same source and show the original date, not the retrieval date.
        risk_line += f" {source_link(basis['url'], 'Основание ' + as_of.strftime('%d.%m'))}."
        sources.append(basis["url"])
    if assessment["change"]:
        risk_line += " " + assessment["change"]
    parts += [f"<b>Обстановка · {SCALE[assessment['level']]}</b>", risk_line,
              "<b>Что изменилось для запасников</b>"]
    published = []

    def observation(event, label, background=False):
        at = instant(event["at"])
        local_at = at.astimezone(local.tzinfo)
        late = "Ранее опубликовано, найдено при этой проверке. " if not background and cutoff and at <= cutoff else ""
        if event.get("date_role") == "report":
            day = at.strftime("%d.%m.%Y") if event.get("date_precision") == "day" else local_at.strftime("%d.%m.%Y")
            if event.get("date_precision") == "day" and cutoff and at.date() == cutoff.astimezone(local.tzinfo).date():
                late = ""  # unknown ordering within that publication date
            title = escape(event["title"].rstrip(" ."))
            return f"{late}Публикация {day}: {title}. {source_link(event['url'],label)}. Дата публикации не обязательно дата события."
        return f"{late}{local_at:%d.%m.%Y %H:%M}: «{escape(event['title'])}». {source_link(event['url'], label)}"

    if official:
        parts.append(observation(official, "Официальная публикация"))
        published.append(official)
    elif report:
        parts.append("Есть сообщения о практике; решения о призыве запасников по мобилизации они не подтверждают.")
    elif status == "no_confirmed_change":
        parts.append("С прошлого выпуска в проверенных источниках не нашли подтверждённых изменений для запасников.")
    else:
        # Incomplete verification is metadata, not the only content of the digest.
        if checked["practice"]:
            parts.append("В просмотренных сообщениях о практике не нашли нового случая, который можно привязать к запасникам.")
        else:
            parts.append("Этот выпуск не установил, были ли новые решения или случаи вызова запасников.")
    if report:
        parts += ["<b>Сообщения о практике</b>" if report.get("axis") else "<b>Сигнал с места, независимо не подтверждён</b>",
                  observation(report, report.get("label") or "Сообщение проекта «Идите лесом»")]
        published.append(report)
    if additional:
        parts.append(observation(additional, additional.get("label") or "Сообщение источника"))
        published.append(additional)
    perspective = official or report
    if not perspective:
        background = next((e for e in history if e["key"] != previous.get("background_key")), None)
        if background:
            background_label = background.get("label") or ("Официальная публикация" if background["kind"] == "official" else "Сообщение проекта, независимо не подтверждено")
            parts += ["<b>За неделю · не новое событие</b>", observation(background, background_label, background=True)]
            perspective = background
    else:
        background = None

    text, watch, references = analysis((perspective or {}).get("topic"), bool(perspective), local,
                                       TULA_CASE not in seen and not previous.get("dated_case_used"))
    if not perspective and not references:
        if complete:
            text = "В проверенной выборке оснований говорить об изменении для запасников нет. Это вывод по выборке, не по всем регионам."
        else:
            text = ("Новых обязанностей для запасников по этим данным не установлено. Без официальной сверки нельзя сделать вывод по стране.")
        watch = ("Оценку изменит новый официальный акт либо независимое подтверждение того, "
                 "что запасников вызывают именно по мобилизации, а не на сборы или для сверки данных.")
    source_urls = sources + [e["url"] for e in published]
    if background:
        source_urls.append(background["url"])
    if references:
        text += " " + " · ".join(source_link(url, label) for url, label in references)
        source_urls.extend(url for url, _ in references)
    if report and not official:
        text += " По этой выборке общероссийский масштаб не определить."
    parts += ["<b>Что это значит</b>", text, "<b>Что изменит оценку</b>", watch]
    effective_seen = set(previous.get("effective_seen") or ())
    for row in evidence:
        if row.get("evidence_kind") != "verified_effective_context":
            continue
        url = canonical_url(row.get("url"))
        try:
            effective = date.fromisoformat(row.get("effective_date") or "")
        except ValueError:
            continue
        if url != "https://garant.ru/products/ipo/prime/doc/415381811" or not -7 <= (effective-local.date()).days <= 7:
            continue
        key = url + (":upcoming" if effective > local.date() else ":effective")
        if key in effective_seen:
            continue
        parts += ["<b>Изменения правил запаса · дата вступления в силу</b>",
                  escape(clean(row.get("title"))) + ". " + escape(clean(row.get("summary"))) + " " + source_link(url,"Текст закона (ГАРАНТ)")]
        source_urls.append(url)
        effective_seen.add(key)
        break
    if politics:
        at = instant(politics["at"]).astimezone(local.tzinfo)
        older = "Ранее опубликовано, найдено при этой проверке. " if cutoff and instant(politics["at"]) <= cutoff else ""
        # No verified translation is available here: keep the sanitized, attributed source title.
        subject = f"«{escape(politics['title'])}»."
        parts += ["<b>Политика и переговоры</b>", f"{older}{at:%d.%m}: {subject} "
                  f"{source_link(politics['url'], politics['source'])}. {politics['why']}"]
        source_urls.append(politics["url"])
    else:
        parts += ["<b>Политика и переговоры</b>",
                  "В просмотренных сообщениях нет новой договорённости или подтверждения её исполнения, которые меняли бы оценку."]
    parts.append(SCALE_NOTE)
    if not complete:
        gaps = []
        if not checked["official"]:
            gaps.append("лента Кремля")
        if not checked["practice"]:
            gaps.append("лента сообщений проекта «Идите лесом»" if extra_checked else "лента сообщений о практике")
        gaps.extend(label for axis,label in (("regional","ЯСИА"),("regional_reports","Невод"),("legal","правовые обзоры")) if axis in extra_checked and not extra_checked[axis])
        if pending:
            gaps.append("есть официальный материал с неясной датой или статусом")
        if cutoff is None:
            gaps.append("нет предыдущего выпуска для сравнения")
        if gaps:
            parts.append("Проверка неполная: " + "; ".join(gaps) + ".")
    links = []
    if checked["official"]:
        links.append(source_link(OFFICIAL_LINK, "Лента Кремля"))
        source_urls.append(OFFICIAL_LINK)
    if checked["practice"]:
        links.append(source_link(CIVIL_LINK, "Открытые сообщения проекта «Идите лесом»"))
        source_urls.append(CIVIL_LINK)
    for axis, url, label in (("regional", "https://ysia.ru", "ЯСИА (поиск по резерву)"),
                             ("regional_reports", "https://nevod.info/news", "Невод (региональные сообщения)"),
                             ("legal", "https://consultant.ru/law/hotdocs", "КонсультантПлюс (правовые обзоры)")):
        if extra_checked.get(axis):
            links.append(source_link(url,label))
            source_urls.append(url)
    if links:
        parts.append("Проверено: " + " · ".join(links))
    if not source_urls:
        parts.append("Не проверены: " + source_link(OFFICIAL_LINK, "лента Кремля") + " и "
                     + source_link(CIVIL_LINK, "лента сообщений о практике") + ".")
        source_urls.extend((OFFICIAL_LINK, CIVIL_LINK))
    risks = ["additional_candidates"] if len(ranked) > len(published) else []
    seen.update({e["key"]: e["at"] for e in published})
    body = "\n\n".join(parts)
    record = {"version": VERSION, "format": FORMAT, "assessment": assessment,
              "politics_source_url": politics["url"] if politics else None, "status": status, "complete": complete, "checked": checked, "extra_checked": extra_checked, "effective_seen": sorted(effective_seen),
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
    assessment = record.get("assessment") or {}
    level = assessment.get("level")
    if level not in SCALE or SCALE.get(level) not in body or "<b>Политика и переговоры</b>" not in body:
        issues.append("missing_assessment_or_politics")
    if level == "green" and (not assessment.get("coverage_complete") or assessment.get("checked_days", 0) < 3):
        issues.append("unsupported_green")
    if level in {"orange", "red"} and (
        not isinstance(assessment.get("basis"), dict)
        or assessment["basis"].get("kind") != "official"
        or signal_grade(assessment["basis"]) != level
    ):
        issues.append("unsupported_escalation")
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
