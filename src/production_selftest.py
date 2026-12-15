"""Regression suite for the canonical stable-v12.1 publisher.

The suite encodes the actual Telegram-feed failures reported by the user and
runs without Telegram or live-news network access before every production run.
"""

from __future__ import annotations

import copy
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import category_reconciler as reconciler
import editorial_gate as gate
import editorial_gate_runner as editorial
import editorial_policy as policy
import media_enforced_runner as media
import news_director as director
import publication_auditor
import publisher
import news_bot_v9 as source_core
import telegram_public_sources


def candidate(
    title: str,
    text: str,
    *,
    source: str = "SakhalinMedia.ru",
    url: str = "https://sakhalinmedia.ru/news/test/",
    category: str = "sakh",
    score: int = 100,
):
    return {
        "title": title,
        "source_text": text,
        "source": source,
        "url": url,
        "category_key": category,
        "category": category,
        "footer": category,
        "score": score,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "title_hash": "a" * 40,
        "topic_cluster": category + ":test",
    }


def assert_review(
    item,
    *,
    approved: bool,
    category: str | None = None,
    reason: str | None = None,
):
    review = director.review_candidate(item)
    assert review["approved"] is approved, (item["title"], review)
    if category is not None:
        assert review.get("corrected_category") == category, (item["title"], review)
    if reason is not None:
        assert review.get("reason") == reason, (item["title"], review)
    return review


def exact_feed_regressions():
    assert_review(
        candidate(
            "В Южно-Сахалинске наградили волонтёров Победы и поисковиков знаком Доброволец Сахалинской области",
            "В арт-резиденции состоялась торжественная церемония награждения.",
            url="https://sakhalinmedia.ru/news/2608836/",
        ),
        approved=False,
        reason="ceremony_or_congratulation",
    )

    assert_review(
        candidate(
            "В этот день, 3 сентября, в 1945 году Советская армия одержала победу над Японией",
            "Исторический материал напоминает о событиях 1945 года.",
            url="https://sakhalinmedia.ru/news/1155672/",
            category="geo",
        ),
        approved=False,
        reason="calendar_or_archive",
    )

    assert_review(
        candidate(
            "РусГидро открыло единый расчётно-информационный центр в Поронайске Сахалинской области",
            "Услугами центра смогут воспользоваться более 20 тысяч жителей Поронайского округа.",
            url="https://sakhalinmedia.ru/news/2608453/",
        ),
        approved=True,
        category="sakh",
    )

    vtb = candidate(
        "Прогноз ВТБ: рынок сбережений в 2026 году вырастет на 8%",
        "По прогнозам ВТБ, объём средств в российских банках достигнет 71 трлн рублей.",
        url="https://sakhalinmedia.ru/news/2608276/",
    )
    assert reconciler.suggest_category(vtb) == "ru_eco"
    assert_review(
        vtb,
        approved=False,
        category="ru_eco",
        reason="importance_below_threshold",
    )

    assert_review(
        candidate(
            "Ветерана Вячеслава Гаврилова поздравили с Днем Победы над милитаристской Японией",
            "Глава города выразил ветерану благодарность.",
            source="Sakh.online",
            url="https://sakh.online/news/18/test",
            category="geo",
        ),
        approved=False,
        reason="ceremony_or_congratulation",
    )

    puppy = candidate(
        "Жительница Южно-Сахалинска лишилась денег при попытке купить щенка в интернете",
        "Полиция расследует дистанционное мошенничество.",
        url="https://sakhalinmedia.ru/news/2607890/",
    )
    puppy_review = assert_review(
        puppy,
        approved=False,
        category="sakh_chp",
        reason="importance_below_threshold",
    )
    assert puppy_review["event_type"] == "fraud", puppy_review

    assert_review(
        candidate(
            "Водитель Урала погиб при опрокидывании грузовика на Итурупе",
            "Грузовой автомобиль сошёл с проезжей части и опрокинулся в кювет.",
            url="https://sakhalinmedia.ru/news/2607800/",
        ),
        approved=True,
        category="sakh_chp",
    )

    assert_review(
        candidate(
            "Путин: российско-японские отношения ухудшились из-за позиции Токио",
            "Президент России заявил, что ответственность лежит на японском правительстве.",
            url="https://sakhalinmedia.ru/news/2607801/",
            category="geo",
        ),
        approved=True,
        category="geo",
    )

    traffic = assert_review(
        candidate(
            "Пять пьяных, 16 без прав: какие правила нарушили водители Сахалина за сутки",
            "Инспекторы ГАИ провели профилактический рейд и пресекли 126 нарушений ПДД.",
            url="https://sakhalinmedia.ru/news/2610302/",
        ),
        approved=False,
        category="sakh",
        reason="routine_traffic_statistics",
    )
    assert traffic["event_type"] == "traffic_enforcement", traffic

    assert_review(
        candidate(
            "Чекунков сообщил о включении программы газификации ДФО в генсхему до 2050 года",
            "Минвостокразвития, Минэнерго, регионы и Газпром определят инвестиции и финансирование.",
            source="TASS",
            url="https://tass.ru/ekonomika/1",
            category="ru_eco",
        ),
        approved=True,
        category="ru_eco",
    )


def service_notice_and_violent_crime_regressions():
    service = candidate(
        "Полиция на Сахалине ищет Александра Ледяева, чтобы вернуть ему вещи и документы",
        "Мужчину разыскивают, чтобы вернуть ему найденные вещи и документы.",
        source="ASTV",
        url="https://astv.ru/news/society/service-notice",
        category="sakh_chp",
    )
    assert_review(
        service,
        approved=False,
        reason="service_or_lost_and_found_notice",
    )

    murder = candidate(
        "Предъявили обвинение: сахалинца, который ранил и удерживал в сожительницу, взяли под стражу",
        (
            "Женщина скончалась в больнице. Мужчине предъявлено обвинение в убийстве "
            "и незаконном лишении свободы женщины. Суд избрал заключение под стражу."
        ),
        source="ASTV",
        url="https://astv.ru/news/criminal/murder-case",
        category="sakh",
    )
    review = assert_review(murder, approved=True, category="sakh_chp")
    assert review["event_type"] == "violent_crime", review
    assert review["title_corrected"] == (
        "Сахалинца заключили под стражу по обвинению в убийстве женщины"
    ), review
    assert "violent_crime_fact_template" in review["title_corrections"], review

    forum = candidate(
        "В Южно-Сахалинске открылся 3-й туристический форум «Маршрут построен»",
        "Участники обсудили туристические направления и культурную программу.",
        source="Sakh.online",
        url="https://sakh.online/news/forum",
    )
    assert_review(
        forum,
        approved=False,
        reason="routine_event_without_outcome",
    )


def scope_and_stream_regressions():
    world_ru = candidate(
        "China and Russia discuss sanctions and the future of bilateral relations",
        "The leaders discussed Russia, sanctions and bilateral relations.",
        source="BBC World",
        url="https://www.bbc.com/news/world-russia-test",
        category="geo",
    )
    assert_review(world_ru, approved=True, category="world_ru")

    generic_world = candidate(
        "China's CO2 emissions fall in the second quarter",
        "The report analyses changes in domestic industrial emissions.",
        source="Guardian World",
        url="https://www.theguardian.com/world/china-emissions-test",
        category="geo",
    )
    assert_review(
        generic_world,
        approved=False,
        reason="no_supported_news_stream",
    )

    it_story = candidate(
        "OpenAI представила новую модель искусственного интеллекта для разработчиков",
        "Компания объявила о выпуске модели и новых инструментах API.",
        source="BBC Technology",
        url="https://www.bbc.com/news/technology-openai-test",
        category="it",
    )
    assert_review(it_story, approved=True, category="it")

    policy_not_it = candidate(
        "Путин: особый правовой режим для обкатки технологий запустят с 1 января",
        "Президент России сообщил о государственном правовом режиме для новых решений.",
        source="SakhalinMedia.ru",
        url="https://sakhalinmedia.ru/news/legal-tech-regime/",
        category="it",
    )
    assert_review(policy_not_it, approved=True, category="ru_pol")

    smoke = candidate(
        "Дым от бушующих в Якутии пожаров дошёл до Курил",
        "Жители Северо-Курильска наблюдают завесу и ощущают запах гари.",
        source="ASTV",
        url="https://astv.ru/news/smoke-kurils",
        category="sakh_chp",
    )
    assert_review(smoke, approved=True, category="sakh_chp")


def boilerplate_and_language_regressions():
    dirty = (
        "Читайте последние актуальные новости главных событий Сахалина на тему X. "
        "ВТБ ожидает, что рынок сбережений России вырастет до 71 трлн рублей. "
        "ВТБ ожидает, что рынок сбережений России вырастет до 71 трлн рублей. "
        "Мы будем присылать вам на почту самые просматриваемые новости за день"
    )
    cleaned = policy.clean_article_text(dirty)
    assert cleaned.count("рынок сбережений") == 1, cleaned
    assert "присылать вам на почту" not in cleaned, cleaned

    assert "foreign" not in gate.infer_topics(
        "Не санаторий и не дача — пенсионеры нашли место у моря"
    )
    assert "foreign" in gate.infer_topics(
        "НАТО усиливает военное присутствие в Европе"
    )
    imoex_text = "Индекс Мосбиржи вырос на открытии торгов"
    imoex_topics = gate.infer_topics(imoex_text)
    imoex_matches = [
        marker for marker in policy.FOREIGN_MARKERS
        if policy.marker_match(imoex_text, marker)
    ]
    assert "foreign" not in imoex_topics, {
        "topics": sorted(imoex_topics), "matches": imoex_matches
    }


def exact_proportion_and_selection_regression():
    assert director.ROLLING_WINDOW == 20
    assert director.TARGET_COUNTS == {
        "local": 6,
        "ru_pol": 4,
        "ru_eco": 4,
        "ru_safety": 3,
        "world": 2,
        "it": 1,
    }
    assert sum(director.TARGET_COUNTS.values()) == 20

    last_posts = []
    groups = (
        ["local"] * 8
        + ["ru_pol"] * 4
        + ["ru_eco"] * 4
        + ["ru_safety"] * 3
        + ["it"]
    )
    category_for_group = {
        "local": "sakh",
        "ru_pol": "ru_pol",
        "ru_eco": "ru_eco",
        "ru_safety": "ru_incident",
        "world": "geo",
        "it": "it",
    }
    for index, group in enumerate(groups):
        last_posts.append({
            "title": f"Synthetic valid post {index}",
            "source": "Synthetic",
            "category_key": category_for_group[group],
            "news_director": {
                "version": director.VERSION,
                "approved": True,
                "group": group,
                "corrected_category": category_for_group[group],
                "event_type": "general",
                "subtype": "general",
            },
        })

    items = [
        candidate(
            "В Южно-Сахалинске восстановили теплоснабжение после аварии",
            "Коммунальные службы восстановили тепло для жителей города.",
            url="https://sakhalinmedia.ru/news/mix-local/",
            category="sakh_chp",
        ),
        candidate(
            "Russia and Britain discuss sanctions and diplomatic relations",
            "The governments discussed sanctions and Russia's relations with Britain.",
            source="BBC World",
            url="https://www.bbc.com/news/mix-world-1",
            category="world_ru",
        ),
        candidate(
            "US and Iran resume negotiations over a ceasefire agreement",
            "The United States and Iran resumed diplomatic talks.",
            source="Reuters",
            url="https://www.reuters.com/world/mix-world-2",
            category="geo",
        ),
    ]

    ordered, report = director.direct_candidates(
        {"last_posts": last_posts},
        items,
        category_map=publisher.core.b.CAT,
        now=datetime(2026, 9, 4, 19, 0, tzinfo=timezone(timedelta(hours=11))),
        ai_reviewer=None,
    )
    assert len(ordered) >= 2, report
    # A routine local service-recovery item must not be promoted as a major
    # emergency merely because its headline mentions an accident.
    assert report["by_url"]["https://sakhalinmedia.ru/news/mix-local/"]["approved"] is False, report
    assert report["by_url"]["https://sakhalinmedia.ru/news/mix-local/"]["reason"] == "low_scale_incident_not_release_worthy", report
    assert report["selected_groups"][:2] == ["world", "world"], report


def astv_metadata_deck_regression():
    # Telegram #819: ASTV's standalone deck was glued to the first full
    # source sentence, and extractive mode reproduced the malformed result.
    url = "https://astv.ru/news/criminal/2026-12-14-example"
    deck = "Подозреваемому оказалось 65 лет"
    lead = (
        "Во Владивостоке полицейские задержали мужчину, которого подозревают "
        "в нападении на прохожего около жилого дома."
    )
    second = (
        "По сообщению полиции, пострадавшего доставили в больницу, где он "
        "позднее умер от полученной травмы."
    )
    page = {
        "title": "Во Владивостоке пенсионер ударил прохожего, а тот умер",
        "desc": deck,
        "article": lead + " " + second,
        "published": datetime.now(timezone.utc),
        "images": [],
    }
    with (
        patch.object(source_core.requests, "get") as get,
        patch.object(source_core.b, "page_info", return_value=page),
        patch.object(source_core.b, "select_image", return_value=(b"fixture", "photo", "ok")),
        patch.object(source_core, "classify", return_value=("ru_incident", 100, "fixture")),
    ):
        get.return_value.text = f'<a href="{url}">article</a>'
        items = source_core.collect_astv_html({})
        assert len(items) == 1, items
        assert items[0]["source_text"] == page["article"], items[0]["source_text"]
        row = publisher.prod._extractive_fallback(items[0])
        assert row and row["body"] == [lead, second], row

        # A headline and a short deck alone cannot qualify as an article.
        page["article"] = ""
        assert source_core.collect_astv_html({}) == []


def astv_visible_deck_regression():
    # Stored captions #819 and #822 exhibited the same deck+lead shape.
    # HTML is an offline reconstruction, not a live site snapshot.
    cases = (
        (
            "Подозреваемому оказалось 65 лет",
            "Во Владивостоке полиция задержала подозреваемого в нападении на прохожего около жилого дома.",
            "Во Владивостоке пенсионер ударил прохожего, а тот умер",
        ),
        (
            "В мэрии объяснили причину густой копоти и рассказали, когда на объекте появятся батарейные циклоны",
            "Жители Корсакова жалуются на работу угольной котельной №3, расположенной в самом центре города.",
            "Жители Корсакова пожаловались на чёрный дым от котельной в центре города",
        ),
    )
    second = "Администрация сообщила о дополнительной проверке по обращениям местных жителей."
    astv = "https://astv.ru/news/society/2026-12-15-example"
    other = "https://example.org/news/society/2026-12-15-example"

    def read_page(url, deck, title, paragraphs):
        html = (
            f'<meta property="og:description" content="{deck}">'
            f'<meta property="og:title" content="{title}">'
            + "".join(f"<p>{x}</p>" for x in paragraphs)
        )
        with patch.object(source_core.b.requests, "get") as get:
            get.return_value.status_code = 200
            get.return_value.text = html
            get.return_value.url = url
            return publisher.prod._original_page_info(url)

    for deck, lead, title in cases:
        page = read_page(astv, deck, title, [deck, lead, second])
        assert page["desc"] == deck, page
        assert page["article"] == lead + " " + second, page
        extracted = publisher.prod._extractive_fallback({
            "title": title, "source_text": page["article"], "url": astv,
        })
        assert extracted and extracted["body"] == [lead, second], extracted

    deck, lead, title = cases[-1]
    unrelated = read_page(other, deck, title, [deck, lead, second])
    assert unrelated["article"] == deck + " " + lead + " " + second, unrelated

    # Without a separate body block, retain the available matching text.
    only = read_page(astv, lead, title, [lead])
    assert only["article"] == lead and only["desc"] == lead, only


def local_feed_quality_regressions():
    astv_metadata_deck_regression()
    weak_accident = candidate(
        "На Сахалине пассажир грузовика пострадал в ДТП",
        "Водитель не справился с управлением. Один пассажир получил травмы и был госпитализирован.",
        url="https://sakhalinmedia.ru/news/regression-weak-accident/",
        category="sakh_chp",
    )
    weak_accident_review = assert_review(
        weak_accident,
        approved=False,
        reason="low_scale_incident_not_release_worthy",
    )
    assert weak_accident_review["seriousness"] <= 69, weak_accident_review

    weak_weather = candidate(
        "Штормовой ветер разгонит облака над Сахалином 4 октября",
        "Синоптики прогнозируют переменную облачность и ветер на отдельных участках побережья.",
        url="https://sakhalinmedia.ru/news/regression-weak-weather/",
        category="sakh",
    )
    weak_weather_review = assert_review(
        weak_weather,
        approved=False,
        reason="weather_without_public_safety_impact",
    )
    assert weak_weather_review["seriousness"] <= 67, weak_weather_review

    real_warning = candidate(
        "МЧС предупредило об опасном шторме на Сахалине",
        "Спасатели предупреждают жителей об опасном ветре и рекомендуют ограничить поездки.",
        url="https://sakhalinmedia.ru/news/regression-real-weather-warning/",
        category="sakh",
    )
    assert_review(real_warning, approved=True, category="sakh")

    category_for_group = {
        "local": "sakh",
        "ru_pol": "ru_pol",
        "ru_eco": "ru_eco",
        "ru_safety": "ru_incident",
        "world": "geo",
        "it": "it",
    }
    balanced_groups = (
        ["local"] * 6
        + ["ru_pol"] * 4
        + ["ru_eco"] * 4
        + ["ru_safety"] * 3
        + ["world"] * 2
        + ["it"]
    )
    history = []
    for index, group in enumerate(balanced_groups):
        history.append({
            "title": f"Balanced synthetic post {index}",
            "source": "Synthetic",
            "category_key": category_for_group[group],
            "news_director": {
                "version": director.VERSION,
                "approved": True,
                "group": group,
                "corrected_category": category_for_group[group],
                "event_type": "general",
                "subtype": "general",
            },
        })

    routine_water = candidate(
        "Часть Южно-Сахалинска останется без воды 4 октября",
        "В нескольких домах на улицах города временно отключат холодную воду из-за плановых работ.",
        url="https://sakhalinmedia.ru/news/regression-routine-water/",
        category="sakh",
    )
    # An ambiguous approved item goes through the actual batch veto path.
    borderline = dict(real_warning, category_key="it")
    batches = []
    def veto(reviews):
        batches.append(director.ai_review_prompt(reviews))
        return {r["id"]: {"newsworthy": False, "importance": 30} for r in reviews}
    reviewed, decision = director.direct_candidates(
        {}, [borderline], category_map=publisher.core.b.CAT, ai_reviewer=veto)
    assert not reviewed and len(batches) == 1 and '"excerpt"' in batches[0], decision
    assert decision["by_url"][borderline["url"]]["reason"] == "independent_editor_veto"
    assert not director.normalize_ai_reviews({"reviews": [{"id": "bad"}]})
    # It can be useful when the local stream is under target...
    assert director.review_candidate(routine_water)["approved"] is True
    # ...but must not extend a full 30% local allocation with routine utility notices.
    ordered, report = director.direct_candidates(
        {"last_posts": history},
        [routine_water],
        category_map=publisher.core.b.CAT,
        now=datetime.now(timezone.utc),
        ai_reviewer=None,
    )
    assert not ordered, report
    assert report["by_url"][routine_water["url"]]["reason"] == "local_mix_saturated_low_priority", report

    fatal_local = candidate(
        "На Итурупе водитель погиб после опрокидывания автомобиля",
        "Водитель погиб на месте после аварии. Обстоятельства происшествия устанавливаются.",
        url="https://sakhalinmedia.ru/news/regression-fatal-local/",
        category="sakh_chp",
    )
    ordered, report = director.direct_candidates(
        {"last_posts": history},
        [fatal_local],
        category_map=publisher.core.b.CAT,
        now=datetime.now(timezone.utc),
        ai_reviewer=None,
    )
    assert ordered and ordered[0]["url"] == fatal_local["url"], report
    assert report["by_url"][fatal_local["url"]]["approved"] is True, report


    over_target = history[:6] + history[7:] + history[:1]
    ordered, report = director.direct_candidates(
        {"last_posts": over_target},
        [fatal_local, real_warning], category_map=publisher.core.b.CAT)
    assert fatal_local not in ordered and real_warning in ordered, report
    for title in ("Пополнить российский Apple ID прямо сейчас можно со скидкой 22%",
                  "В России впервые утвердили ГОСТ на борщ и другие русские блюда"):
        assert not director.review_candidate(candidate(title, title))["approved"], title


def source_diversity_regression():
    astv_one = candidate(
        "В Южно-Сахалинске после аварии восстановили теплоснабжение 30 домов",
        "Коммунальные службы устранили повреждение сети и вернули тепло жителям.",
        source="ASTV",
        url="https://astv.ru/news/source-diversity-1",
        category="sakh_chp",
    )
    astv_two = candidate(
        "На Сахалине пожарные эвакуировали жильцов многоэтажного дома",
        "Из здания эвакуировали жителей, пострадавших нет.",
        source="ASTV",
        url="https://astv.ru/news/source-diversity-2",
        category="sakh_chp",
    )
    interfax = candidate(
        "Правительство России утвердило программу развития транспорта",
        "Правительство утвердило государственную программу развития транспортной инфраструктуры.",
        source="Interfax",
        url="https://www.interfax.ru/russia/source-diversity-3",
        category="ru_pol",
    )

    ordered, report = director.direct_candidates(
        {"last_posts": []},
        [astv_one, astv_two, interfax],
        category_map=publisher.core.b.CAT,
        now=datetime.now(timezone(timedelta(hours=11))),
        ai_reviewer=None,
    )
    assert len(ordered) >= 2, report
    assert len({item["source"] for item in ordered[:2]}) == 2, report


def repetition_regression():
    prior = []
    for index in range(2):
        prior.append({
            "title": f"Сахалинец перевёл мошенникам {index + 1} миллион рублей",
            "source": "SakhalinMedia.ru",
            "category_key": "sakh_chp",
            "news_director": {
                "version": director.VERSION,
                "approved": True,
                "group": "local",
                "corrected_category": "sakh_chp",
                "event_type": "fraud",
                "subtype": "fraud",
            },
        })

    new_fraud = candidate(
        "Житель Южно-Сахалинска перевёл мошенникам 3 миллиона рублей",
        "Полиция расследует дистанционное мошенничество.",
        url="https://sakhalinmedia.ru/news/new-fraud/",
        category="sakh_chp",
    )
    strong_local = candidate(
        "После аварии в Южно-Сахалинске восстановили теплоснабжение 30 домов",
        "Коммунальные службы устранили повреждение сети.",
        url="https://sakhalinmedia.ru/news/heating/",
        category="sakh_chp",
    )

    ordered, report = director.direct_candidates(
        {"last_posts": prior},
        [new_fraud, strong_local],
        category_map=publisher.core.b.CAT,
        now=datetime.now(timezone(timedelta(hours=11))),
        ai_reviewer=None,
    )
    assert all(item["url"] != new_fraud["url"] for item in ordered), report
    assert report["by_url"][new_fraud["url"]]["reason"] == "event_quota_exhausted"


def final_contract_and_auditor_regressions():
    murder = candidate(
        "Предъявили обвинение: сахалинца, который ранил и удерживал в сожительницу, взяли под стражу",
        (
            "Женщина скончалась в больнице. Мужчине предъявлено обвинение в убийстве "
            "и незаконном лишении свободы женщины. Суд избрал заключение под стражу."
        ),
        source="ASTV",
        url="https://astv.ru/news/criminal/murder-contract",
        category="sakh",
    )
    review = director.review_candidate(murder)
    murder["title_original"] = murder["title"]
    murder["title"] = review["title_corrected"]
    murder["category_key"] = "sakh_chp"
    row = {
        "title_ru": review["title_corrected"],
        "body": [
            "Женщина скончалась в больнице.",
            "Мужчине предъявлено обвинение в убийстве и суд избрал заключение под стражу.",
        ],
        "editorial_mode": "extractive_fallback",
    }
    contract = director.validate_final(murder, row)
    assert contract["approved"] is True, contract

    state = {
        "last_posts": [{
            "title": "Полиция на Сахалине ищет владельца, чтобы вернуть документы",
            "source": "ASTV",
            "category_key": "sakh_chp",
            "url": "https://astv.ru/news/bad-v12-post",
            "source_text_excerpt": "Полиция хочет вернуть владельцу найденные документы.",
            "publisher_version": "stable-v12.0",
            "time_sakhalin": datetime.now(timezone(timedelta(hours=11))).isoformat(),
        }]
    }
    audit = publication_auditor.audit_recent_posts(
        state,
        category_map=publisher.core.b.CAT,
        render_caption=publisher.core.b.caption,
        mutate=False,
    )
    assert audit["checked"] == 1
    assert len(audit["anomalies"]) == 1, audit
    assert not audit["corrected"] and not audit["deleted"]


    # Telegram deleteMessage is idempotent from the state machine's point of
    # view: if the verified target chat says the message is already absent, the
    # repository must retire the stale post instead of remaining permanently red.
    stale = {
        "last_posts": [{
            "title": "СберУниверситет объявил дату X конференции Больше чем обучение",
            "source": "SakhalinMedia.ru",
            "category_key": "ru_pol",
            "url": "https://sakhalinmedia.ru/news/2641962/",
            "source_text_excerpt": "",
            "publisher_version": "stable-v12.1",
            "time_sakhalin": datetime.now(timezone(timedelta(hours=11))).isoformat(),
            "telegram_message_id": 356,
            "telegram_chat_id": "test-chat",
        }]
    }
    original_telegram_call = publication_auditor._telegram_call
    publication_auditor._telegram_call = lambda method, data: {
        "ok": False,
        "description": "Bad Request: message to delete not found",
    }
    try:
        reconciled = publication_auditor.audit_recent_posts(
            stale,
            category_map=publisher.core.b.CAT,
            render_caption=publisher.core.b.caption,
            mutate=True,
        )
    finally:
        publication_auditor._telegram_call = original_telegram_call

    assert reconciled["unresolved"] == 0, reconciled
    assert not reconciled["failed_actions"], reconciled
    assert len(reconciled["deleted"]) == 1, reconciled
    assert reconciled["deleted"][0]["message_id"] == 356, reconciled
    assert reconciled["deleted"][0]["already_absent"] is True, reconciled
    assert stale["last_posts"][0]["auto_deleted"] is True, stale
    assert stale["last_posts"][0]["post_audit"]["auto_action"] == "already_absent_reconciled", stale


def openrouter_resilience_regression():
    class FakeResponse:
        def __init__(self, payload):
            self._payload = payload
            self.status_code = 200
            self.text = ""
            self.headers = {}

        def json(self):
            return self._payload

    responses = [
        FakeResponse({"model": "free/empty", "choices": [{"message": {"content": ""}}]}),
        FakeResponse({"model": "free/invalid", "choices": [{"message": {"content": "not-json"}}]}),
        FakeResponse({"model": "free/valid", "choices": [{"message": {"content": '{"ok": true}'}}]}),
    ]
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        return responses.pop(0)

    names = (
        "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENROUTER_FALLBACK_MODELS",
        "OPENROUTER_MAX_ATTEMPTS", "OPENROUTER_RETRY_BASE_SECONDS",
    )
    saved_env = {name: os.environ.get(name) for name in names}
    saved_post = editorial.core.b.requests.post
    saved_open = editorial._OPENROUTER_CIRCUIT_OPEN
    saved_reason = editorial._OPENROUTER_CIRCUIT_REASON

    try:
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        os.environ["OPENROUTER_MODEL"] = ""
        os.environ["OPENROUTER_FALLBACK_MODELS"] = ""
        os.environ["OPENROUTER_MAX_ATTEMPTS"] = "3"
        os.environ["OPENROUTER_RETRY_BASE_SECONDS"] = "0"
        editorial._OPENROUTER_CIRCUIT_OPEN = False
        editorial._OPENROUTER_CIRCUIT_REASON = ""
        editorial.core.b.requests.post = fake_post
        raw = editorial.resilient_openrouter(
            [{"role": "user", "content": "Return JSON"}],
            max_tokens=128,
        )
        assert editorial.core.b.parse_obj(raw) == {"ok": True}
        assert len(calls) == 3
        assert all(call["json"]["response_format"] == {"type": "json_object"} for call in calls)
        assert [call["json"]["model"] for call in calls] == ["openrouter/free"] * 3

        prod = publisher.prod
        foreign = {
            "title": "Foreign source with a headline in English",
            "source_text": "The available full article is also in English.",
            "category_key": "geo",
        }
        local = {
            "title": "На Сахалине подрядчик устранил повреждение теплоцентрали",
            "source_text": "Аварийная бригада ночью заменила повреждённый участок трубы "
            "и проверила герметичность соединений перед заполнением контура. "
            "Управляющие организации утром начали проверку параметров отопления "
            "в домах на аварийном участке городской сети.",
            "category_key": "sakh_chp",
        }
        free_draft = "google/gemma-4-26b-a4b-it:free"
        empty_plans_before = prod.core.b.STATS["ai_draft_empty_plan"]
        calls.clear()
        responses.extend(FakeResponse({
            "model": free_draft,
            "usage": {"completion_tokens": 1100},
            "choices": [{"finish_reason": "length", "message": {"content": ""}}],
        }) for _ in range(3))

        def draft_through_adapter(candidate, last_error):
            assert prod.ORDINARY_DRAFT.get()
            return editorial.core.b.parse_obj(editorial.resilient_openrouter(
                [{"role": "user", "content": "Return JSON"}]
            ))

        with patch.object(prod, "_AI_CALLS", 0), patch.object(prod, "AI_CALL_BUDGET", 4), \
             patch.object(publisher.core, "generate_grounded", side_effect=draft_through_adapter) as draft:
            assert prod.valid_post_v99(foreign) is None
            draft.assert_called_once()
            assert prod._AI_CALLS == 1
            assert prod.core.b.STATS["ai_draft_empty_plan"] == empty_plans_before + 1
            assert not prod.ORDINARY_DRAFT.get()
            assert "finish_reason=length completion_tokens=1100" in editorial._OPENROUTER_CIRCUIT_REASON
            assert [call["json"]["model"] for call in calls] == ["openrouter/free", free_draft, "openrouter/free"]
            assert prod.valid_post_v99(local)["editorial_mode"] == "extractive_fallback"
            draft.assert_called_once()

        # Replay two distinct draft candidates that each receive empty/429/empty.
        unavailable_before = prod.core.b.STATS["ai_draft_unavailable_plan"]
        empty_before = prod.core.b.STATS["ai_draft_empty_plan"]
        for _ in range(2):
            first = FakeResponse({"choices": [{"finish_reason": "length", "message": {"content": ""}}]})
            limited = FakeResponse({})
            limited.status_code = 429
            last = FakeResponse({"choices": [{"finish_reason": "length", "message": {"content": ""}}]})
            responses.extend([first, limited, last])
        with patch.object(prod, "_AI_CALLS", 0), patch.object(prod, "AI_CALL_BUDGET", 4), \
             patch.object(publisher.core, "generate_grounded", side_effect=draft_through_adapter):
            assert prod.valid_post_v99(foreign) is None
            assert prod.valid_post_v99({**foreign, "title": "Another editorial candidate"}) is None
            assert prod._AI_CALLS == 2
            assert prod.core.b.STATS["ai_draft_empty_plan"] == empty_before
            assert prod.core.b.STATS["ai_draft_unavailable_plan"] == unavailable_before + 2

        scope = prod.ORDINARY_DRAFT.set(True)
        try:
            os.environ["OPENROUTER_MODEL"] = "configured/model:free"
            assert editorial._openrouter_model_plan() == ["configured/model:free", "openrouter/free", "openrouter/free"]
        finally:
            prod.ORDINARY_DRAFT.reset(scope)

        # A usable draft rejected for correctable editorial problems may still
        # get one rewrite, and it sees the reason rather than repeating blindly.
        with patch.object(prod, "_AI_CALLS", 0), patch.object(prod, "AI_CALL_BUDGET", 4), \
             patch.object(publisher.core, "generate_grounded", side_effect=[{"body": []}, {"body": ["ok"]}]) as draft, \
             patch.object(prod, "_validate_generated_v99", side_effect=[["body_too_short"], []]):
            assert prod.valid_post_v99(foreign) == {"body": ["ok"]}
            assert draft.call_args_list[1].args[1] == "body_too_short"
            assert not prod.ORDINARY_DRAFT.get()
    finally:
        editorial.core.b.requests.post = saved_post
        editorial._OPENROUTER_CIRCUIT_OPEN = saved_open
        editorial._OPENROUTER_CIRCUIT_REASON = saved_reason
        for name, value in saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value




def ai_translation_and_scope_regressions():
    # Sakh.online boilerplate must not turn federal Putin/VEF stories into local news.
    putin = candidate(
        "Владимир Путин выступил на пленарном заседании ВЭФ-2026 во Владивостоке",
        (
            'Читайте последние актуальные новости главных событий Сахалина на тему '
            '"Владимир Путин выступил на пленарном заседании ВЭФ-2026 во Владивостоке" '
            'в ленте новостей на сайте Sakh.online. На заседании выступил Президент '
            'Российской Федерации Владимир Путин.'
        ),
        source="Sakh.online",
        url="https://sakh.online/news/18/test-putin/",
        category="ru_pol",
    )
    assert policy.classify(putin).category_key == "ru_pol", policy.classify(putin).to_dict()

    economy = candidate(
        "Путин: за 11 лет в развитие Дальнего Востока привлекли 25 трлн рублей",
        (
            'Читайте последние актуальные новости главных событий Сахалина на тему '
            '"Путин: за 11 лет в развитие Дальнего Востока привлекли 25 трлн рублей" '
            'в ленте новостей на сайте Sakh.online. Президент России сообщил об инвестициях.'
        ),
        source="Sakh.online",
        url="https://sakh.online/news/18/test-economy/",
        category="ru_eco",
    )
    assert policy.classify(economy).category_key == "ru_eco", policy.classify(economy).to_dict()

    bbc = candidate(
        "Rosenberg: Putin threat to Britain is part of Russia campaign against West",
        "The BBC analysis says the threat is part of a broader Russian campaign against the West.",
        source="BBC World",
        url="https://www.bbc.com/news/test-russia-threat",
        category="world_ru",
    )
    assert policy.classify(bbc).category_key == "world_ru", policy.classify(bbc).to_dict()

    # A grounded foreign translation may survive an unavailable second reviewer,
    # but only when every paragraph carries exact source evidence and hedging is preserved.
    foreign = candidate(
        "Russian drone hits Ukrainian security headquarters, Zelensky says",
        (
            "A Russian drone hit a Ukrainian security headquarters, Zelensky says. "
            "Officials said the building was damaged in the attack and emergency crews responded."
        ),
        source="BBC World",
        url="https://www.bbc.com/news/test-drone",
        category="world_ru",
    )
    row = {
        "reject": False,
        "title_ru": "Зеленский заявил об ударе российского дрона по штабу украинской службы безопасности",
        "title_evidence": "Russian drone hits Ukrainian security headquarters, Zelensky says",
        "body": [
            "Зеленский заявил, что российский беспилотник ударил по штабу украинской службы безопасности.",
            "По словам официальных лиц, здание было повреждено, после атаки на место прибыли экстренные службы.",
        ],
        "body_evidence": [
            "A Russian drone hit a Ukrainian security headquarters, Zelensky says",
            "Officials said the building was damaged in the attack and emergency crews responded",
        ],
        "footer": foreign["footer"],
    }
    original_budget = editorial.AI_AUDIT_BUDGET
    try:
        editorial.AI_AUDIT_BUDGET = 0
        verdict = editorial._review(foreign, row)
    finally:
        editorial.AI_AUDIT_BUDGET = original_budget
    assert verdict.get("approved") is True, verdict
    assert verdict.get("mode") == "deterministic+grounded_translation", verdict

    unsafe = dict(row)
    unsafe["title_ru"] = "Российский дрон уничтожил украинский штаб"
    unsafe["title_evidence"] = "Russian drone might hit Ukrainian security headquarters, officials say"
    foreign2 = dict(foreign)
    foreign2["title"] = "Russian drone might hit Ukrainian security headquarters, officials say"
    foreign2["source_text"] = (
        "Russian drone might hit Ukrainian security headquarters, officials say. "
        "Officials said the building was damaged in the attack and emergency crews responded."
    )
    assert editorial._grounded_translation_safe(foreign2, unsafe) is False



def final_russian_title_and_it_regressions():
    assert policy.headline_is_russian(
        "Nvidia покупает AI-платформу Hugging Face за 12,9 млрд долларов"
    )
    assert not policy.headline_is_russian(
        "Russian drone hits Ukrainian security headquarters, Zelensky says"
    )

    assert publisher.core.b.nums("$12.9bn") == publisher.core.b.nums("12,9 млрд") == {"12.9"}

    it_candidate = candidate(
        "Nvidia strikes $12.9bn deal to buy AI platform Hugging Face",
        "Nvidia agreed a $12.9bn deal to buy AI platform Hugging Face. The companies announced the transaction on Friday.",
        source="Guardian Technology",
        url="https://www.theguardian.com/technology/test-nvidia",
        category="it",
    )
    it_row = {
        "reject": False,
        "title_ru": "Nvidia покупает AI-платформу Hugging Face за 12,9 млрд долларов",
        "title_evidence": "Nvidia strikes $12.9bn deal to buy AI platform Hugging Face",
        "body": [
            "Nvidia договорилась купить платформу искусственного интеллекта Hugging Face за 12,9 млрд долларов.",
            "Компании объявили о сделке в пятницу; условия основаны на опубликованной информации источника.",
        ],
        "body_evidence": [
            "Nvidia agreed a $12.9bn deal to buy AI platform Hugging Face",
            "The companies announced the transaction on Friday",
        ],
        "footer": it_candidate["footer"],
    }
    generated_errors = publisher.prod._validate_generated_v99(it_row, it_candidate)
    assert "latin_ratio_high" not in generated_errors, generated_errors
    assert not any(error.startswith("invented_numbers:") for error in generated_errors), generated_errors

    world = candidate(
        "Russian drone hits Ukrainian security headquarters, Zelensky says",
        (
            "A Russian drone has hit the headquarters of the Security Service of Ukraine in Kyiv, "
            "Ukrainian President Volodymyr Zelensky has said. Officials said the building was damaged."
        ),
        source="BBC World",
        url="https://www.bbc.com/news/test-final-title",
        category="world_ru",
    )
    world["category"] = "🌍 Мир о России"
    world["footer"] = "МИР О РОССИИ"
    row = {
        "reject": False,
        "title_ru": "Российский дрон ударил по штаб-квартире СБУ в Киеве, заявил Зеленский",
        "title_evidence": "Russian drone hits Ukrainian security headquarters, Zelensky says",
        "body": [
            "Президент Украины Владимир Зеленский заявил, что российский беспилотник ударил по штаб-квартире СБУ в Киеве.",
            "По словам официальных лиц, здание было повреждено в результате атаки.",
        ],
        "body_evidence": [
            "A Russian drone has hit the headquarters of the Security Service of Ukraine in Kyiv",
            "Officials said the building was damaged",
        ],
        "footer": world["footer"],
        "editorial_gate": {
            "approved": True,
            "title_matches_source": 100,
            "category_matches_story": 100,
            "facts_supported": True,
            "meaning_changed": False,
        },
    }
    contract = policy.final_contract(world, row)
    assert contract["approved"] is True, contract
    assert contract["foreign_evidence_ok"] is True, contract

    # Recreate the stored publisher record, including pre-source_title history.
    saved = {"title": row["title_ru"], "source_text_excerpt": world["source_text"],
             "category_key": "world_ru", "source": world["source"], "url": world["url"],
             "published_row": row, "news_director": {"title_corrected": world["title"]},
             "publisher_version": publisher.VERSION}
    for source_title in (None, world["title"]):
        saved["source_title"] = source_title
        report = publication_auditor.audit_recent_posts(
            {"last_posts": [saved]}, category_map=publisher.core.b.CAT,
            render_caption=publisher.core.b.caption, mutate=False)
        assert report["passed"] == 1, report
    corrupted = copy.deepcopy(saved)
    corrupted["published_row"]["body_evidence"][0] = "Unsigned material absent from this source."
    report = publication_auditor.audit_recent_posts(
        {"last_posts": [corrupted]}, category_map=publisher.core.b.CAT,
        render_caption=publisher.core.b.caption, mutate=False)
    assert report["unresolved"] == 1, report

    bad = dict(row)
    bad["title_ru"] = world["title"]
    bad_contract = policy.final_contract(world, bad)
    assert bad_contract["approved"] is False, bad_contract
    assert "title_not_russian" in bad_contract["issues"], bad_contract

    world["_news_director"] = {
        "approved": True,
        "title_corrected": world["title"],
        "corrected_category": "world_ru",
        "group": "world",
        "event_type": "military_security",
        "seriousness": 95,
        "threshold": 78,
    }
    original_refresh = publisher._refresh_editorial_gate
    try:
        publisher._refresh_editorial_gate = lambda _candidate, draft: draft
        repaired, repaired_contract, _mode = publisher._attempt_final_autocorrection(world, row)
    finally:
        publisher._refresh_editorial_gate = original_refresh
    assert repaired is not None, repaired_contract
    assert repaired["title_ru"] == row["title_ru"], repaired
    assert policy.headline_is_russian(repaired["title_ru"]), repaired


def current_live_defect_regressions():
    # Internal recommendation-system explainers are IT subject matter, but not
    # release-worthy major IT events without a concrete material event.
    low_value_it = candidate(
        (
            "Почти в любом сервисе с персональной лентой рекомендации подбирает "
            "цепочка из большого количества моделей. В Яндексе проверили , "
            "может ли всю цепочку заменить одна нейросеть"
        ),
        (
            "В умных колонках с Алисой музыку подбирает каскад из десятков алгоритмов. "
            "Каждый из них обучают отдельно, а признаки инженеры подбирают вручную."
        ),
        source="TechMedia (@techmedia)",
        url="https://t.me/techmedia/regression-low-value-it",
        category="it",
    )
    low_value_review = director.review_candidate(low_value_it)
    assert low_value_review["approved"] is False, low_value_review
    assert low_value_review["hard_reject"] is True, low_value_review
    assert low_value_review["reason"] == "routine_it_explainer", low_value_review

    material_it = candidate(
        "Google представила новую модель Gemini для разработчиков",
        "Компания выпустила новую модель и открыла к ней доступ через API.",
        source="TechMedia (@techmedia)",
        url="https://t.me/techmedia/regression-major-it",
        category="it",
    )
    material_review = director.review_candidate(material_it)
    assert material_review["approved"] is True, material_review
    assert material_review["event_type"] == "major_it", material_review

    # Exact weak posts observed in the live Telegram feed must fail closed.
    weak_live_cases = [
        (
            candidate(
                "В понедельник часть Южно-Сахалинска останется без воды: список адресов",
                "",
                url="https://sakhalinmedia.ru/news/regression-water-addresses/",
                category="sakh",
            ),
            "hyperlocal_service_disruption",
        ),
        (
            candidate(
                "Третьи сутки без воды: жители дома на улице Жириновского в Южно-Сахалинске бьют тревогу",
                "",
                url="https://sakhalinmedia.ru/news/regression-one-house-water/",
                category="sakh",
            ),
            "hyperlocal_service_disruption",
        ),
        (
            candidate(
                "Жители домов в южно-сахалинском ЖК Уюн провели несколько суток без воды",
                "",
                url="https://sakhalinmedia.ru/news/regression-uyun-water/",
                category="sakh",
            ),
            "hyperlocal_service_disruption",
        ),
        (
            candidate(
                "Спектакль по роману Толстого открыл новый театральный сезон в сахалинском Чехов-центре",
                "",
                url="https://sakhalinmedia.ru/news/regression-theatre/",
                category="sakh",
            ),
            "routine_culture_event",
        ),
        (
            candidate(
                "В ChatGPT появилась виртуальная ПРИМЕРОЧНАЯ — чат-бот покажет, как на вас сидит одежда, а понравившиеся товары можно добавить в избранное",
                "",
                source="TechMedia (@techmedia)",
                url="https://t.me/techmedia/regression-fitting-room",
                category="it",
            ),
            "soft_consumer_it_feature",
        ),
        (
            candidate(
                "Claude может сдать вас полиции — 30-летняя девушка из Флориды использовала ИИ как личный дневник , но получила нож в спину",
                "",
                source="TechMedia (@techmedia)",
                url="https://t.me/techmedia/regression-claude-anecdote",
                category="it",
            ),
            "sensational_it_anecdote",
        ),
        (
            candidate(
                "Руководитель безопасности OpenAI ушел, раскритиковав культуру компании",
                "",
                source="Guardian Technology",
                url="https://www.theguardian.com/technology/regression-openai-personnel",
                category="it",
            ),
            "routine_it_personnel_change",
        ),
        (
            candidate(
                "Тормозить и не пытался: момент массового ДТП в Южно-Сахалинске попал на видео",
                "",
                source="ASTV",
                url="https://astv.ru/news/regression-video-crash",
                category="sakh_chp",
            ),
            "tabloid_incident_video",
        ),
    ]
    for weak_item, expected_reason in weak_live_cases:
        weak_review = director.review_candidate(weak_item)
        assert weak_review["approved"] is False, (weak_item["title"], weak_review)
        assert weak_review["hard_reject"] is True, (weak_item["title"], weak_review)
        assert weak_review["reason"] == expected_reason, (weak_item["title"], weak_review)

    local_statement = candidate(
        "Министр Ольга Орлова рассказала о поддержке семей, «Сахалинском долголетии» и новых мерах соцзащиты",
        "Министр рассказала о действующих программах поддержки семей и старшего поколения.",
        source="Sakh.online",
        url="https://sakh.online/news/regression-minister-statement",
        category="sakh",
    )
    local_statement_review = director.review_candidate(local_statement)
    assert local_statement_review["approved"] is False, local_statement_review
    assert local_statement_review["reason"] == "local_official_statement_without_decision", local_statement_review
    assert local_statement_review["seriousness"] <= 66, local_statement_review

    # Nearby material cases must remain publishable.
    city_outage = candidate(
        "Авария оставила без воды 50 тысяч жителей Южно-Сахалинска",
        "Из-за аварии на магистральном водоводе без воды остались около 50 тысяч жителей города.",
        source="ASTV",
        url="https://astv.ru/news/regression-citywide-water",
        category="sakh",
    )
    city_outage_review = director.review_candidate(city_outage)
    assert city_outage_review["approved"] is True, city_outage_review

    material_security_it = candidate(
        "Пентагон прекратил использование инструментов ИИ от Anthropic",
        "Минобороны США прекратило использование инструментов Anthropic после официального решения.",
        source="BBC Technology",
        url="https://www.bbc.com/news/regression-anthropic-pentagon",
        category="it",
    )
    assert director.review_candidate(material_security_it)["approved"] is True

    local_policy_decision = candidate(
        "Министр здравоохранения Сахалина утвердил новую программу льготного лекарственного обеспечения",
        "Министр утвердил программу, которая меняет порядок обеспечения льготными лекарствами.",
        source="Sakh.online",
        url="https://sakh.online/news/regression-minister-decision",
        category="sakh",
    )
    local_policy_review = director.review_candidate(local_policy_decision)
    assert local_policy_review["approved"] is True, local_policy_review
    assert local_policy_review["event_type"] == "political_decision", local_policy_review

    # Product/brand press releases must not fill the economy or politics stream.
    corporate_conference = candidate(
        "СберУниверситет объявил дату X конференции Больше чем обучение",
        (
            "СберУниверситет анонсировал конференцию об обучении и развитии. "
            "Она пройдет 23 и 24 октября, сообщает пресс-служба Сбера."
        ),
        source="SakhalinMedia.ru",
        url="https://sakhalinmedia.ru/news/2641962/",
        category="ru_pol",
    )
    conference_review = director.review_candidate(corporate_conference)
    assert conference_review["approved"] is False, conference_review
    assert conference_review["hard_reject"] is True, conference_review
    assert conference_review["reason"] == "corporate_product_or_brand_pr", conference_review
    assert policy.classify(corporate_conference).category_key is None, policy.classify(corporate_conference).to_dict()
    assert policy._is_policy(corporate_conference["title"]) is False

    # Retrospective Telegram audit may have only the headline; the bad post must
    # still fail closed and become deletable inside the 48h mutation window.
    title_only_conference = dict(corporate_conference)
    title_only_conference["source_text"] = ""
    title_only_review = director.review_candidate(title_only_conference)
    assert title_only_review["approved"] is False, title_only_review
    assert title_only_review["reason"] == "corporate_product_or_brand_pr", title_only_review

    # Nearby legitimate government action must stay in the political stream.
    government_program = candidate(
        "Правительство России утвердило программу развития транспорта",
        "Правительство утвердило государственную программу развития транспортной инфраструктуры.",
        source="Interfax",
        url="https://www.interfax.ru/russia/policy-regression/",
        category="ru_pol",
    )
    government_review = director.review_candidate(government_program)
    assert government_review["approved"] is True, government_review
    assert government_review["corrected_category"] == "ru_pol", government_review
    assert government_review["event_type"] == "political_decision", government_review

    for title, body in (
        (
            "В Сбере появилась первая в России инвестиционная копилка для подростков с 14 лет",
            "К новому учебному году СберИнвестиции запускают сервис, сообщает пресс-служба Сбера.",
        ),
        (
            "Сбер открывает клиентам доступ к цифровому рублю",
            "Сбер подготовил сервисы и сообщает об этом через пресс-службу Сбера.",
        ),
        (
            "Сбер стремится задавать новую планку качества в развитии городской среды регионов",
            "Старший вице-президент выступил на сессии, сообщает пресс-служба Сбера.",
        ),
    ):
        review = director.review_candidate(candidate(title, body, category="ru_eco"))
        assert review["approved"] is False, review
        assert review["reason"] == "corporate_product_or_brand_pr", review

    # Exact current-feed false approvals: none constitutes a material story.
    weak_headlines = (
        (
            "Исследование Frank RG: уровень доверия к СберИнвестициям самый высокий в России",
            "ru_eco", "brand_trust_ranking_pr",
        ),
        (
            "Anthropic запретили унижать Claude, потому что верят, что у нейронки есть ДУША",
            "it", "sensational_ai_claim",
        ),
        (
            "OpenAI и Anthropic тайно готовятся к ИИ-катастрофе, которая оставит человечество без интернета, воды и электричества",
            "it", "sensational_ai_claim",
        ),
        (
            "AI-аватара инвестиционного советника запустят в рамках инвестиционных инструментов",
            "ru_eco", "soft_finance_ai_promo",
        ),
    )
    for title, category_key, expected_reason in weak_headlines:
        item = candidate(title, "", category=category_key)
        review = director.review_candidate(item)
        assert not review["approved"] and review["hard_reject"], (title, review)
        assert review["reason"] == expected_reason, (title, review)

    # Nearby real policy, cyber incident and material product releases survive.
    for good in (
        candidate(
            "Банк России утвердил новую норму по обязательным резервам",
            "Центральный банк утвердил изменения в нормативные требования к резервированию.",
            category="ru_eco",
        ),
        candidate(
            "OpenAI выпустила новую модель для разработчиков",
            "Компания официально представила новую модель и API для разработчиков.",
            category="it",
        ),
        candidate(
            "Anthropic раскрыла последствия масштабной утечки пользовательских данных",
            "Компания сообщила о расследовании утечки данных пользователей.",
            category="it",
        ),
    ):
        good_review = director.review_candidate(good)
        assert good_review["approved"] is True, good_review

    brand_survey = candidate(
        "Сбер вошёл в тройку любимых брендов россиян",
        (
            "В исследовании приняли участие 30 тысяч человек старше 18 лет. "
            "Респондентов просили назвать марку или компанию, которую они считают самой любимой."
        ),
        category="ru_eco",
        url="https://sakhalinmedia.ru/news/2631910/",
    )
    brand_review = director.review_candidate(brand_survey)
    assert brand_review["approved"] is False, brand_review
    assert brand_review["reason"] == "advertorial_or_corporate_pr", brand_review

    attempted_fraud = candidate(
        "Жительницу Углегорска едва не обманули на деньги под предлогом замены домофона",
        (
            "Углегорские полицейские возбудили уголовное дело по факту мошенничества, "
            "жертвой которого стала 53-летняя местная жительница. "
            "Об этом сообщает пресс-служба УМВД России по Сахалинской области."
        ),
        category="sakh_chp",
        url="https://sakhalinmedia.ru/news/2631938/",
    )
    attempted_review = director.review_candidate(attempted_fraud)
    assert attempted_review["event_type"] == "fraud", attempted_review
    assert attempted_review["approved"] is False, attempted_review
    assert attempted_review["reason"] == "importance_below_threshold", attempted_review
    assert attempted_review["seriousness"] <= 67, attempted_review

    # UAVs are the background cause here; the headline action is regulation.
    admin = candidate(
        "Правительство РФ готовится к отмене проверок пострадавших от БПЛА проверок",
        (
            "Правительство РФ работает над снижением административной нагрузки. "
            "Речь идет о неналоговых проверках организаций и объектов гражданской "
            "инфраструктуры, пострадавших от атак беспилотников. Нормативный акт подготовлен."
        ),
        category="ru_security",
    )
    review = director.review_candidate(admin)
    assert review["approved"] is True, review
    assert review["corrected_category"] == "ru_pol", review
    assert review["event_type"] == "political_decision", review
    assert review["title_corrected"] == (
        "Правительство РФ готовит отмену неналоговых проверок для "
        "пострадавшей от БПЛА инфраструктуры"
    ), review
    assert not policy.title_quality_issues(review["title_corrected"]), review
    assert any(
        issue.startswith("repeated_title_token:проверок")
        for issue in policy.title_quality_issues(admin["title"])
    )

    # Deleted historical posts must not distort the 30/20/20/15/10/5 mix.
    balance = director.balance_snapshot({
        "last_posts": [
            {
                "title": "Deleted bank promo",
                "category_key": "ru_eco",
                "auto_deleted": True,
                "news_director": {
                    "version": director.VERSION,
                    "approved": True,
                    "group": "ru_eco",
                    "corrected_category": "ru_eco",
                    "event_type": "macro_economy",
                },
            }
        ]
    })
    assert balance["valid_posts_counted"] == 0, balance

    # When a second stream exists, a release may not contain two items from one group.
    local = candidate(
        "В Южно-Сахалинске восстановили теплоснабжение после аварии",
        "Коммунальные службы восстановили тепло жителям после повреждения сети.",
        category="sakh_chp",
        url="https://sakhalinmedia.ru/news/v121-local/",
    )
    local2 = candidate(
        "На Итурупе водитель погиб в аварии грузовика",
        "Мужчина погиб после опрокидывания автомобиля.",
        category="sakh_chp",
        url="https://sakhalinmedia.ru/news/v121-local2/",
    )
    economy = candidate(
        "Банк России сохранил ключевую ставку на прежнем уровне",
        "Совет директоров Банка России принял решение по ключевой ставке.",
        source="TASS",
        category="ru_eco",
        url="https://tass.ru/ekonomika/v121-rate/",
    )
    ordered, report = director.direct_candidates(
        {"last_posts": []},
        [local, local2, economy],
        category_map=publisher.core.b.CAT,
        now=datetime.now(timezone.utc),
        ai_reviewer=None,
    )
    assert len(ordered) >= 2, report
    first_two_groups = [ordered[i]["_news_director"]["group"] for i in range(2)]
    assert len(set(first_two_groups)) == 2, (first_two_groups, report)



def mandatory_telegram_source_regressions():
    configured = {
        str(item.get("handle") or "").strip().lstrip("@")
        for item in source_core.TELEGRAM_PUBLIC_SOURCES
    }
    assert {"techmedia", "exploitex", "rbc_news", "tass_world"} <= configured, configured
    assert callable(source_core.collect_public_telegram)
    world_sources = [
        source for source in source_core.TELEGRAM_PUBLIC_SOURCES
        if source.get("vertical") == "diplomacy"
    ]
    assert {source["handle"] for source in world_sources} == {
        "rbc_news", "tass_world"
    }
    assert source_core._telegram_stream_classification(
        91,
        "Трамп и Путин договорились об изменении поставок дизеля",
        "Россия и США обсудили соглашение об ограничениях поставок.",
        "https://t.me/tass_world/100",
        vertical="diplomacy",
    )[0] != "it"

    fixture = """
    <div class="tgme_widget_message js-widget_message" data-post="techmedia/12345">
      <div class="tgme_widget_message_text js-message_text">
        OpenAI выпустила важное обновление ChatGPT для разработчиков.<br>
        Компания изменила работу API и добавила новые инструменты для агентных задач.
      </div>
      <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn.example/tech.jpg')"></a>
      <time datetime="2026-10-01T08:15:00+00:00"></time>
    </div>
    <div class="tgme_widget_message js-widget_message" data-post="exploitex/67890">
      <div class="tgme_widget_message_text js-message_text">
        В России обсуждают новые правила для VPN-сервисов и хостингов.<br>
        Изменения затрагивают операторов инфраструктуры и пользователей сервисов.
      </div>
      <time datetime="2026-10-01T08:20:00+00:00"></time>
    </div>
    """

    by_handle = {
        str(item.get("handle")): item
        for item in telegram_public_sources.PUBLIC_TELEGRAM_SOURCES
    }
    tech = telegram_public_sources.parse_public_channel(
        fixture, by_handle["techmedia"]
    )
    exploit = telegram_public_sources.parse_public_channel(
        fixture, by_handle["exploitex"]
    )
    assert len(tech) == 1, tech
    assert len(exploit) == 1, exploit
    assert tech[0]["url"] == "https://t.me/techmedia/12345", tech[0]
    assert tech[0]["image_url"] == "https://cdn.example/tech.jpg", tech[0]
    assert "OpenAI" in tech[0]["text"], tech[0]
    assert exploit[0]["url"] == "https://t.me/exploitex/67890", exploit[0]
    assert "VPN" in exploit[0]["text"], exploit[0]

    now = datetime.now(timezone.utc)
    strong = {
        "url": "https://t.me/rbc_news/123456",
        "published_at": now,
        "title": "Трамп и Путин договорились об изменении поставок дизельного топлива",
        "text": (
            "Представители США и России обсудили условия соглашения о поставках "
            "дизельного топлива. Переговоры затронули сроки действия ограничений "
            "и порядок согласования дальнейших поставок."
        ),
        "image_url": "https://cdn.telegram.org/file/real-source.jpg",
    }
    weak = {**strong, "url": "https://t.me/rbc_news/123457",
            "title": "Советы по выбору одежды от редакции"}
    federal = {**strong, "url": "https://t.me/rbc_news/123458",
               "title": "Правительство России утвердило федеральный бюджет",
               "text": "Правительство России утвердило федеральный бюджет. Решение определяет расходы на следующий год."}
    original_fetch = source_core.telegram_sources.fetch_public_channel
    original_select = source_core.b.select_image
    try:
        source_core.telegram_sources.fetch_public_channel = (
            lambda src: [strong, weak, federal]
            if src.get("handle") == "rbc_news" else []
        )
        source_core.b.select_image = (
            lambda images, title: (
                b"p" * 12000, images[0]["url"], "ok"
            )
        )
        wire_rows = source_core.collect_public_telegram({
            "published_urls": [], "published_title_hashes": [],
        })
    finally:
        source_core.telegram_sources.fetch_public_channel = original_fetch
        source_core.b.select_image = original_select
    assert {r["url"] for r in wire_rows} == {strong["url"], federal["url"]}, wire_rows
    assert wire_rows[1]["category_key"] in {"ru_eco", "ru_pol"}, wire_rows
    assert wire_rows[0]["source"].startswith("RBC News"), wire_rows
    assert wire_rows[0]["category_key"] != "it", wire_rows
    assert wire_rows[0]["image"] == b"p" * 12000, wire_rows



def tass_world_backfill_regression():
    # The general feed's first 16 entries do not include important diplomacy
    # further down. The new pass must inspect a bounded deeper window without
    # inventing source facts, relaxing image policy, or rereading early entries.
    now = datetime.now(timezone.utc)
    stamp = now.timetuple()
    early_title = "Трамп и Путин договорились об условиях поставок топлива"
    strong_title = "Трамп и Путин согласовали сделку о поставках дизеля после переговоров"
    article_text = (
        "На переговорах обсуждались условия международных поставок дизельного "
        "топлива, сроки и порядок исполнения соответствующего соглашения. "
        "Представители участников переговоров уточнили, что практические "
        "механизмы поставок и ограничения требуют отдельного согласования."
    )
    def rss_entry(title, link):
        return {
            "title": title,
            "link": link,
            "published_parsed": stamp,
            "summary": "Обсуждались условия поставок и соглашения.",
        }
    entries = [
        rss_entry(
            early_title if i == 0 else f"Спортивные новости России номер {i}",
            f"https://tass.ru/mezhdunarodnaya-panorama/{100+i}",
        )
        for i in range(16)
    ]
    strong_url = "https://tass.ru/mezhdunarodnaya-panorama/28202579"
    entries.extend([
        rss_entry("Трамп поздравил политиков с праздником",
                  "https://tass.ru/mezhdunarodnaya-panorama/201"),
        rss_entry(strong_title, "https://evil.example/redirect"),
        rss_entry(strong_title, strong_url),
    ])

    class FakeResponse:
        content = b"fake rss"
        def raise_for_status(self):
            return None

    saved = (
        source_core.requests.get, source_core.feedparser.parse,
        source_core.b.page_info, source_core.b.select_image,
    )
    fetched = []
    seen_urls = []
    try:
        source_core.requests.get = lambda url, **kwargs: FakeResponse()
        source_core.feedparser.parse = lambda content: type(
            "Feed", (), {"entries": entries}
        )()
        def fake_page(url):
            seen_urls.append(url)
            return {
                "title": strong_title,
                "url": url,
                "desc": article_text,
                "article": article_text,
                "published": now,
                "images": [{"url": "https://cdn.tass.ru/real.jpg", "source": "article",
                            "context": strong_title}],
            }
        source_core.b.page_info = fake_page
        def fake_select(images, title):
            fetched.append(title)
            return b"x" * 12000, "https://cdn.tass.ru/real.jpg", "ok"
        source_core.b.select_image = fake_select
        result = source_core.collect_tass_world_backfill({
            "published_urls": [],
            "published_title_hashes": [],
        })
    finally:
        (source_core.requests.get, source_core.feedparser.parse,
         source_core.b.page_info, source_core.b.select_image) = saved

    assert len(result) == 1, result
    item = result[0]
    assert item["url"] == strong_url, item
    assert item["source"] == "TASS" and item["source_text"], item
    assert item["image_url"] == "https://cdn.tass.ru/real.jpg", item
    assert item["reason"].startswith("tass_world_backfill:"), item
    assert seen_urls == [strong_url], seen_urls
    assert fetched == [strong_title], fetched
    assert source_core._tass_world_title_eligible(
        "Трамп поздравил политиков с праздником",
        "https://tass.ru/mezhdunarodnaya-panorama/201",
    ) is False
    assert source_core._tass_world_title_eligible(
        strong_title, "https://evil.example/redirect",
    ) is False

    # The final editorial director, not the source adapter, remains sovereign.
    review = director.review_candidate(item)
    assert review["group"] != "local", review
    assert review["approved"] is True, review
    # Russian source sentences can use safe extractive-first with zero AI quota.
    assert publisher.prod._extractive_fallback(item) is not None


def hard_reject_sber_and_foreign_auto_regressions():
    # User-provided Telegram incidents.  Yacht was source media, but a picture
    # of a vacation does not turn the Sber insurance promotion into economy news.
    weak = (
        (
            "СберСтрахование жизни: граждане рассказали, как копят на летний отпуск",
            "Многие начинают копить на летний отпуск уже осенью и выбирают финансовый инструмент.",
            "ru_eco", "sber_routine_promotion",
        ),
        (
            "Toyota объявила отзыв 228 тысяч минивэнов в США — в чем проблема",
            "Сиденья Sienna Hybrid могут не удерживаться в фиксированном положении.",
            "geo", "foreign_vehicle_recall_out_of_scope",
        ),
        (
            "СберНПФ: молодежь стала чаще копить на пенсию",
            "Пресс-служба банка рассказала об исследовании накоплений.",
            "ru_eco", "sber_routine_promotion",
        ),
        (
            "СберУниверситет анонсировал конференцию о цифровом обучении",
            "Сбер сообщил дату конференции.",
            "ru_pol", "corporate_product_or_brand_pr",
        ),
        (
            "СберИнвестиции представили новый накопительный продукт",
            "Сбер представил продукт для клиентов.",
            "ru_eco", "sber_routine_promotion",
        ),
    )
    for title, body, category, reason in weak:
        candidate_row = candidate(title, body, category=category)
        result = director.review_candidate(candidate_row)
        assert result["approved"] is False, result
        assert result["hard_reject"] is True, result
        assert result["reason"] == reason, result

    # Do not suppress a real banking incident simply because Sber is named.
    for title in (
        "Сбербанк объявил дефолт по облигациям",
        "В Сбербанке произошёл массовый сбой платежей",
        "Сбербанк сообщил об утечке данных клиентов",
    ):
        assert not policy._is_sber_routine_promotion(title), title
    assert policy._is_foreign_vehicle_recall(
        "Toyota отзывает автомобили из-за неисправных сидений"
    )
    assert not policy._is_foreign_vehicle_recall(
        "Toyota прекратила поставки в Россию из-за санкций США"
    )
    assert not policy._is_foreign_vehicle_recall(
        "США ввели новые санкции против автомобильной промышленности"
    )


def version_and_media_regressions():
    assert publisher.VERSION == "stable-v12.1"
    assert publisher.media.VERSION == "stable-v12.1"
    assert publisher.core.VERSION == "stable-v12.1"
    assert publisher.core.b.IMAGE_REQUIRED is True
    assert director.VERSION == "director-v2.4"
    assert policy.VERSION == "policy-v2.8"

    good_media = {
        "image": b"x" * 12000,
        "image_url": "https://sakhalinmedia.ru/f/big/news-photo.jpg",
        "image_hash": "f" * 40,
    }
    assert media._is_source_media(good_media)[0] is True
    assert media._is_source_media({})[0] is False


def extractive_parent_roundup_regression():
    # Saved #815: the parent title must not be used for one unrelated item.
    bad = {
        "title": "Неделя с SakhalinMedia: прямая линия президента, налоги и новые выплаты для мам",
        "source_text": "Конфликтные медведи на СахалинеВ первом фрагменте подборки речь идёт о животных. "
        "Следующий фрагмент содержит отдельную новость об изменении ставок.",
        "category_key": "ru_eco",
        "url": "https://sakhalinmedia.ru/news/2711214/",
    }
    # Ordinary source article, not the parent anthology.
    good = {
        "title": "На Сахалине подрядчик устранил повреждение теплоцентрали",
        "source_text": "Аварийная бригада ночью заменила повреждённый участок трубы "
        "и проверила герметичность соединений перед заполнением контура. "
        "Управляющие организации утром начали проверку параметров отопления "
        "в домах на аварийном участке городской сети.",
        "category_key": "sakh_chp",
        "url": "https://sakhalinmedia.ru/news/example-direct-story/",
    }
    with patch.object(
        publisher.core, "generate_grounded", side_effect=AssertionError("unexpected provider call")
    ) as generate:
        assert publisher.prod.is_parent_roundup(bad)
        assert publisher.prod._extractive_fallback(bad) is None
        assert publisher.prod.valid_post_v99(bad) is None
        edited = dict(bad, title="На Сахалине рассказали о ситуации с медведями", title_original=bad["title"])
        assert publisher.prod.valid_post_v99(edited) is None
        assert not publisher.prod.is_parent_roundup(good)
        row = publisher.prod.valid_post_v99(good)
        assert row and row["editorial_mode"] == "extractive_fallback"
        generate.assert_not_called()


def main():
    extractive_parent_roundup_regression()
    tass_world_backfill_regression()
    mandatory_telegram_source_regressions()
    hard_reject_sber_and_foreign_auto_regressions()
    exact_feed_regressions()
    service_notice_and_violent_crime_regressions()
    scope_and_stream_regressions()
    boilerplate_and_language_regressions()
    exact_proportion_and_selection_regression()
    astv_visible_deck_regression()
    local_feed_quality_regressions()
    source_diversity_regression()
    repetition_regression()
    final_contract_and_auditor_regressions()
    openrouter_resilience_regression()
    ai_translation_and_scope_regressions()
    final_russian_title_and_it_regressions()
    current_live_defect_regressions()
    version_and_media_regressions()
    print("stable-v12.1 production self-test: ALL PASS")


if __name__ == "__main__":
    main()


# responder-only-emergency-regression-v1
# Emergency-service personnel are provenance/actors, not proof that an emergency occurred.
def _test_responder_words_do_not_create_emergency():
    import editorial_policy as _policy

    benign = {
        "title": "Сахалинские спасатели помогли ветерану ВОВ с уборкой участка",
        "source_text": "Сотрудники управления ГО, ЧС и ПБ убрали опавшую листву и мусор у дома ветерана.",
        "source": "ASTV",
        "url": "https://astv.ru/news/society/example",
        "category_key": "sakh",
    }
    benign_class = _policy.classify(benign)
    assert benign_class.event_type != "major_emergency", benign_class
    assert benign_class.category_key == "sakh", benign_class

    actual_fire = dict(benign)
    actual_fire["title"] = "Спасатели тушили пожар в жилом доме в Южно-Сахалинске"
    actual_fire["source_text"] = "В жилом доме произошёл пожар, спасатели ликвидировали открытое горение."
    fire_class = _policy.classify(actual_fire)
    assert fire_class.event_type == "major_emergency", fire_class
    assert fire_class.category_key == "sakh_chp", fire_class


_test_responder_words_do_not_create_emergency()
