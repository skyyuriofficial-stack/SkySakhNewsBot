"""Independent, bounded reserve-context discovery. No search snippets as proof.

Each source retains its actual scope and date. Legal summaries are NOT official
publication; Nevod collects reports, not a census or proof of mobilisation.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import re
from urllib.parse import urljoin, urlsplit

import feedparser
import requests

INDEX = 'https://nevod.info/news'
REGIONAL = 'https://ysia.ru/?s=резервистов&feed=rss2'
LEGAL_INDEX = 'https://www.consultant.ru/law/hotdocs/'
AGE_DOC = 'https://www.garant.ru/products/ipo/prime/doc/415381811/'
STATUS = {k: {} for k in ('regional', 'regional_reports', 'legal')}
UA = {'User-Agent': 'Mozilla/5.0 SkySakhNewsBot/1.0'}
RESERVE_CONTEXT = re.compile(r'запасник|резервист|(?:в|из)\s+запас[ае]|мобилизационн\w*\s+(?:предписан|людск\w*\s+резерв)|воинск\w*\s+уч[её]т|уточнени\w*\s+(?:данн|сведен)', re.I)
LEGAL_CONTEXT = re.compile(r'воинск\w*\s+(?:уч[её]т|обязанност)|военн\w*\s+сбор|пребыван\w*\s+в\s+запасе|нахожден\w*\s+.*?\s+в\s+запасе|мобилизац|резервист|запасник|повестк', re.I)


def _get(url):
    r = requests.get(url, headers=UA, timeout=(5, 12))
    r.raise_for_status()
    if urlsplit(r.url).scheme != 'https' or urlsplit(r.url).hostname != urlsplit(url).hostname:
        raise ValueError('unexpected source redirect')
    return r


def _status(axis, now, count=0):
    STATUS[axis] = {'state': 'reachable' if count else 'unavailable',
                    'checked_at_utc': now.isoformat(), 'sampled': count}


def _date(value):
    try:
        ts = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def _fresh(ts, now, days=7):
    return ts is not None and timedelta(0) <= now - ts <= timedelta(days=days)


def _plain(value):
    from mobilization_sources import clean
    return clean(value)


def _first_sentences(value, limit=270):
    s = _plain(value)
    if len(s) <= limit:
        return s
    sentences = re.split(r'(?<=[.!?])\s+', s)
    chosen = ''
    for sentence in sentences:
        if len(chosen + ' ' + sentence) > limit:
            break
        chosen = (chosen + ' ' + sentence).strip()
    return chosen or s[:limit].rsplit(' ', 1)[0] + '…'


def _nevod_article(url, now):
    try:
        page = _get(url).text[:500_000]
        entries = []
        for raw in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S|re.I):
            try:
                entries.append(json.loads(raw))
            except ValueError:
                continue
        article = next((v for v in entries if isinstance(v, dict) and v.get('@type') == 'Article'
                        and v.get('mainEntityOfPage') == url), None)
        if not article:
            return None
        ts = _date(article.get('datePublished'))
        text = _plain(' '.join(re.findall(r'<p[^>]+class=["\']nw-text["\'][^>]*>(.*?)</p>', page, re.S|re.I)))
        if not _fresh(ts, now) or not text or not RESERVE_CONTEXT.search(text):
            return None
        # First-party links from the article, not the related-articles section.
        source_block = re.split(r'<a[^>]+href=["\']/\?e=', page, maxsplit=1)[0]
        original = next(iter(re.findall(r'https://t\.me/iditelesom_help/\d+', source_block)), '')
        region = re.search(r'<p class="nv-lead">.*?<a[^>]*>(.*?)</a>',page,re.S|re.I)
        region_name = _plain(region[1]) if region else ''
        headline = (region_name + ': ' if region_name else '') + _first_sentences(text, 220)
        return {'group':'civil_society','trust':88,'source':'Невод', 'title':headline,
                'summary':text[:900], 'url':url,'published_utc':ts.isoformat(),
                'date_precision':'day','date_role':'report', 'origin_url':original,
                'evidence_kind':'verified_regional_report'}
    except (requests.RequestException, ValueError):
        return None


def fetch_nevod(now):
    _status('regional_reports', now)
    try:
        page = _get(INDEX).text[:750_000]
    except (requests.RequestException, ValueError):
        return []
    # Use only the list entry to discover candidates; verify the article itself.
    candidates, total = [], 0
    for path, tail in re.findall(r'<a[^>]+class=["\']nw-t["\'][^>]+href=["\'](/event/\d+)["\'][^>]*>(.*?)</li>', page, re.S|re.I):
        total += 1
        if RESERVE_CONTEXT.search(_plain(tail)):
            candidates.append(urljoin(INDEX,path))
    if total < 5:
        return []
    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = [r for r in pool.map(lambda u:_nevod_article(u,now), list(dict.fromkeys(candidates))[:16]) if r]
    # The index is reachable, not proof that all underlying reports are verified.
    _status('regional_reports', now, total)
    return rows


def fetch_regional(now):
    _status('regional', now)
    try:
        feed = feedparser.parse(_get(REGIONAL).content)
    except (requests.RequestException, ValueError):
        return []
    out = []
    for entry in feed.entries[:20]:
        from mobilization_sources import parse_entry_dt
        ts = parse_entry_dt(entry)
        url = str(entry.get('link') or '')
        title = _plain(entry.get('title'))
        if (not _fresh(ts,now) or urlsplit(url).hostname != 'ysia.ru'
                or not re.search(r'резервист|мобилизационн\w*\s+людск\w*\s+резерв',title,re.I)):
            continue
        try:
            page = _get(url).text[:1_200_000]
            h1 = re.search(r'<h1[^>]*>(.*?)</h1>',page,re.S|re.I)
            if not h1 or _plain(h1[1]).casefold() != title.casefold():
                continue
            # Independent article date, not the time of collection or feed update.
            meta = re.search(r'<meta\s+property=["\']article:published_time["\']\s+content=["\']([^"\']+)',page,re.I)
            if not meta or _date(meta[1]) != ts:
                continue
            summary = _plain(entry.get('summary'))
            out.append({'group':'civil_society','trust':90,'source':'ЯСИА','title':title,
                        'summary':summary[:900],'url':url,'published_utc':ts.isoformat(),
                        'date_role':'report','evidence_kind':'verified_regional_media'})
        except (requests.RequestException,ValueError):
            continue
    _status('regional',now,len(feed.entries))
    return out


def _law_annotation(url,now):
    try:
        page = _get(url).text[:600_000]
        title = re.search(r'<h1[^>]*>(.*?)</h1>',page,re.S|re.I)
        annotation = re.search(r'<div class="hot-docs-page__annotation">(.*?)</div>',page,re.S)
        day = re.search(r'Дата публикации на сайте:</span>\s*(\d{2}\.\d{2}\.\d{4})',page)
        doc = re.search(r'<a href="(https://www\.consultant\.ru/document/cons_doc_LAW_\d+/)"',page)
        if not all((title,annotation,day,doc)):
            return None
        ts = datetime.strptime(day[1],'%d.%m.%Y').replace(tzinfo=timezone.utc)
        headline, detail = _plain(title[1]), _plain(annotation[1])
        if not _fresh(ts,now) or not LEGAL_CONTEXT.search(headline+' '+detail):
            return None
        text_page = _get(doc[1]).text[:1_000_000]
        if not re.search(r'Федеральный закон|Указ Президента|Постановление Правительства|Приказ Министерства|Приказ Минобороны',_plain(text_page),re.I):
            return None
        return {'group':'law','trust':97,'source':'КонсультантПлюс (копия акта и аннотация)',
                'title':_first_sentences(headline+'; '+detail), 'summary':detail[:900],
                'url':url,'published_utc':ts.isoformat(),'date_precision':'day','date_role':'report',
                'evidence_kind':'verified_legal_review','document_url':doc[1]}
    except (requests.RequestException,ValueError):
        return None


def fetch_legal(now):
    _status('legal',now)
    rows = []
    try:
        page = _get(LEGAL_INDEX).text[:1_000_000]
        cards = re.split(r'<div class="hot-docs-list__item">',page)[1:]
        links=[]
        for card in cards:
            link = re.search(r'href="(/law/hotdocs/\d+\.html)"',card)
            if link and LEGAL_CONTEXT.search(_plain(card)):
                links.append(urljoin(LEGAL_INDEX,link[1]))
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows.extend(r for r in pool.map(lambda u:_law_annotation(u,now),list(dict.fromkeys(links))[:8]) if r)
        _status('legal',now,len(cards))
    except (requests.RequestException,ValueError):
        pass
    # Time-bounded legislation watch: re-read actual text before every release.
    # It is an effective-date context, never a new decision on the report day.
    if datetime(2026,12,25,tzinfo=timezone.utc) <= now <= datetime(2027,1,7,tzinfo=timezone.utc):
        try:
            legal = _plain(_get(AGE_DOC).text[:1_000_000])
            if all(re.search(p,legal,re.I) for p in (r'399-ФЗ',r'1 января 2027',r'предельного возраста пребывания в запасе',r'50 до 54 лет',r'45 до 49 лет',r'вправе подать',r'55 лет',r'50 лет')):
                rows.append({'group':'law','trust':98,'source':'ГАРАНТ (текст 399-ФЗ)','url':AGE_DOC,
                    'title':'Федеральный закон №399-ФЗ от 16.12.2026',
                    'summary':'С 1 января 2027 года предельный возраст запаса женщин-офицеров — 55 лет, женщин с иными званиями — 50 лет. Ранее переведённые в отставку по возрасту могут подать заявление о зачислении в запас; автоматического возврата нет.',
                    'published_utc':'2026-12-16T00:00:00+00:00','effective_date':'2027-01-01',
                    'evidence_kind':'verified_effective_context'})
        except (requests.RequestException,ValueError):
            pass
    return rows


def collect(now=None):
    now = now or datetime.now(timezone.utc)
    with ThreadPoolExecutor(max_workers=3) as pool:
        return [r for group in pool.map(lambda fn:fn(now),(fetch_nevod,fetch_regional,fetch_legal)) for r in group]
