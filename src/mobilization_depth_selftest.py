"""Offline regressions. Never sends Telegram or contacts an LLM."""
import unittest
from unittest.mock import patch
import mobilization_depth as q


class DepthTests(unittest.TestCase):
    def test_query_no_frozen_month(self):
        rows = q.dated_queries([('isw', 'Russia mobilization September 2026 when:4d', 'en', 'US'), ('law', '1322096-8 when:7d', 'ru', 'RU')])
        self.assertNotIn('September', rows[0][1])
        self.assertIn('when:4d', rows[0][1])
        self.assertEqual(rows[1][1], '1322096-8 when:7d')

    def test_civil_no_invented_purpose(self):
        out = q.direct_civil_claim({'title': 'Повестки запасникам', 'summary': 'Запасники сообщают о повестках в нескольких регионах.', 'published_utc': '2026-11-01T09:00:00+00:00'})
        self.assertNotIn('уточнение учётных', out)
        self.assertIn('не установлена', out)
        self.assertIn('2026-11-01', out)

    def test_civil_contract_not_records(self):
        out = q.direct_civil_claim({'title': 'Запасников вызывают', 'summary': 'Запасникам вручают повестки для заключения контракта.', 'published_utc': '2026-11-01T09:00:00+00:00'})
        self.assertIn('контрактная служба', out)
        self.assertNotIn('уточнение учётных', out)

    def test_quote_is_literal(self):
        body = 'Преамбула. Неисполнение решения губернатора, принятого в пределах его компетенции, влечет административный штраф. Следующее положение.'
        result = q.literal_quote(body, r'Неисполнение решения')
        self.assertIn(result, body)
        self.assertLessEqual(len(result.split()), 22)

    def test_current_snapshot_not_removed_by_baseline(self):
        a = {'url': 'https://sozd.duma.gov.ru/bill/1322096-8', 'group': 'law', 'title': 'Историческая дата', 'summary': '1322096-8 принят в первом чтении 27.10.2026', 'legal_role': 'first_reading_baseline', 'trust': 100}
        b = {**a, 'summary': '1322096-8 сведения из текущей карточки', 'legal_role': 'stage_snapshot', 'retrieved_text': '1322096-8 сведения из текущей карточки', 'evidence_kind': 'retrieved_legal_text'}
        result = q.merge_evidence([a], [b])
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]['legal_role'], 'stage_snapshot')
        self.assertEqual(result[1]['evidence_kind'], 'historical_reference')
        self.assertEqual(result[0]['event_family'], result[1]['event_family'])

    def test_bad_quote_rejected(self):
        issues = q.depth_issues({'legal_quotes': [{'source_id': 1, 'text': 'Объявлена мобилизация'}]}, [{'id': 1, 'retrieved_text': 'Такого решения нет'}])
        self.assertIn('quotation_not_in_retrieved_document', issues)

    def test_levels_require_support(self):
        d = {'assessment': {'near_term': 'НИЗКИЙ — указ не найден', 'staffing': 'УМЕРЕННОЕ', 'infrastructure': 'СРЕДНЯЯ'}}
        out = q.enrich_draft(d, [])
        self.assertTrue(out['assessment']['near_term'].startswith('НЕДОСТАТОЧНО'))
        self.assertEqual(q.depth_issues(out, []), [])

    def test_quote_only_fulltext(self):
        d = q.enrich_draft({'legal': 'Обзор', 'assessment': {}}, [{'id': 1, 'group': 'law', 'legal_role': 'bill_text', 'summary': 'Пересказ', 'literal_quote': 'Неисполнение решения'}])
        self.assertEqual(d['legal_quotes'], [])

    def test_html_escaped(self):
        d = {'headline': '<test>', 'short': 'Нет данных', 'legal': 'Норма <script>', 'practice': 'Ограничение', 'assessment': {}}
        out = q.format_message(d, [], 'morning')
        self.assertIn('&lt;test&gt;', out)
        self.assertNotIn('<script>', out)

    def test_visible_limit(self):
        self.assertEqual(q.visible_units('<b>abc</b>'), 3)
        self.assertEqual(q.visible_units('🇷🇺'), 4)

    def test_retrieval_does_not_invent_effective_date(self):
        class Resp:
            status_code = 200
            text = 'Неисполнение решения губернатора влечет административный штраф. ' * 20
        rows = q.fetch_legal_snapshots(lambda *a, **kw: Resp(), lambda t: t)
        for row in rows:
            self.assertIsNone(row['published_utc'])
            self.assertIs(row['current_stage_verified'], False)
            self.assertIn(row['literal_quote'], row['retrieved_text'])

    def test_model_flag_cannot_bypass_risk_check(self):
        d = {'depth_version': q.VERSION, 'assessment': {'near_term': 'НИЗКИЙ — указа нет'}}
        out = q.enrich_draft(d, [])
        self.assertTrue(out['assessment']['near_term'].startswith('НЕДОСТАТОЧНО'))

    def test_old_law_does_not_prove_current_staffing(self):
        row = {'id': 1, 'group': 'law', 'summary': 'Закон о мобилизационной подготовке и комплектовании войск', 'published_utc': '2026-10-27T00:00:00+00:00'}
        basis = {'source_ids': [1], 'reasoning': 'Подробное объяснение с причинной связью, которое однако не подкреплено текущим кадровым наблюдением.', 'evidence_excerpt': row['summary']}
        self.assertFalse(q.supported_basis(basis, {1: row}, 'staffing'))

    def test_sber_inflections_and_real_exceptions(self):
        import editorial_policy as policy
        for title in ('В Сбере рассказали, как копить на отпуск', 'Клиенты Сбера рассказали о накоплениях', 'Сбер рассказал, как избежать банкротства'):
            self.assertTrue(policy._is_sber_routine_promotion(title), title)
        for title in ('Сбер объявил дефолт по обязательствам', 'У Сбера произошёл масштабный сбой платежей'):
            self.assertFalse(policy._is_sber_routine_promotion(title), title)
        self.assertTrue(policy._is_foreign_vehicle_recall('Toyota объявила отзыв 228 тысяч минивэнов в США — в чем проблема'))

    def test_reader_first_digest_with_conditional_impacts(self):
        import mobilization_sources as sources
        import mobilization_digest_final as final
        import mobilization_digest as digest
        evidence = sources.verified_legal_reference_rows() + [{
            'group': 'civil_society',
            'trust': 84,
            'source': 'Идите лесом',
            'title': 'Запасникам: выезд, повестки и мобилизационное предписание',
            'summary': (
                'В проект обращаются запасники и родственники. Многие спрашивают '
                'про уточнение учётных данных, военные сборы, мобилизационные '
                'предписания, выезд из России и неявку в военкомат.'
            ),
            'url': 'https://t.me/iditelesom_help/8304',
            'published_utc': '2026-11-13T12:00:00+00:00',
        }]
        evidence = q.merge_evidence(evidence, [])
        draft = q.enrich_draft(final.safe_fallback_draft(evidence), evidence)
        text = q.format_message(draft, evidence, 'morning')
        for required in (
            '<b>Главное</b>',
            'Что может стать строже',
            'Что действует сейчас',
            'Что стало легче?',
            'Повестки: что происходит на практике',
            'Оценка риска',
            'Проверить первоисточники',
            '3–5 тыс.',
            '30–50 тыс.',
            '300 тыс.',
            '31-ФЗ',
            '757',
            '27.10.2026',
            'https://t.me/iditelesom_help/8304',
            'https://sozd.duma.gov.ru/bill/1322096-8',
        ):
            self.assertIn(required, text, required)
        self.assertIn('Если норму примут', text)
        self.assertIn('актуальный статус', text)
        self.assertNotIn('<b>Раздельная оценка</b>', text)
        self.assertNotIn('<b>Право: содержание и последствия</b>', text)
        self.assertNotIn('[10]', text)
        self.assertNotIn('Фрагмент нормы:', text)
        self.assertLessEqual(q.visible_units(text), 4000)
        self.assertLessEqual(len(text), 4000)
        self.assertEqual(final._rendered_digest_issues(text, evidence), [])
        self.assertEqual(final._reader_issues(text, evidence), [])
        draft["previous_civil_report"] = draft["rendered_civil_report"]
        repeated = q.format_message(draft, evidence, "evening")
        self.assertIn("уже разбирали в прошлом выпуске", repeated)
        self.assertNotIn("уже разбирали в прошлом выпуске", text)
        old_layout = text.replace("Что действует сейчас", "Право: содержание и последствия")
        self.assertTrue(final._reader_issues(old_layout, evidence))
        footnotes = text.replace("«Идите лесом» · сообщение", "[10]")
        self.assertIn("attributed_civil_report_missing", final._reader_issues(footnotes, evidence))

    def test_no_unverified_improvement_and_no_fabricated_stage(self):
        draft = {
            'headline': 'Сведения о повестках',
            'short': 'Сведения требуют проверки',
            'legal': 'Текст нормы только из непроверенного заголовка',
            'practice': 'Не хватает данных',
            'assessment': {'started': 'НЕ УСТАНОВЛЕН ПО ВЫБОРКЕ',
                           'near_term': 'НЕДОСТАТОЧНО ДАННЫХ'},
        }
        evidence = [{'id': 1, 'group': 'law', 'legal_role': 'stage_snapshot',
                     'summary': '1322096-8 — стадия требует проверки',
                     'url': 'https://example.org/1'}]
        self.assertIsNone(q._plain_language_legal(draft, evidence))
        text = q.format_message(draft, evidence, 'evening')
        self.assertIn('Текущую стадию документов', text)
        self.assertNotIn('27.10.2026', text)
        self.assertIn('недостаточно', text.lower())
        self.assertLessEqual(q.visible_units(text), 4000)

    def test_long_live_layout_preserves_law_and_attribution(self):
        legal = ('Полная юридическая норма: проект не равен действующему закону. ' * 20).strip()
        evidence = [{'id': i, 'url': f'https://example.org/{i}', 'group': 'civil_society'} for i in range(1, 5)]
        draft = {
            'headline': 'Проверка юридического статуса и региональной практики',
            'short': 'Повторяющийся вводный текст. ' * 12,
            'legal': legal,
            'items': [{'text': 'Сообщение проекта: ' + ('Региональный факт, требующий проверки. ' * 12), 'source_ids': [i]} for i in range(1, 5)],
            'practice': 'Оговорка об ограниченности наблюдений. ' * 10,
            'section_sources': {'legal': [], 'practice': [1, 2]},
            'assessment': {key: 'НЕДОСТАТОЧНО ДАННЫХ — вывод ограничен имеющимися свидетельствами.' for key in ('started', 'near_term', 'staffing', 'infrastructure', 'large_wave_decision')},
        }
        out = q.format_message(draft, evidence, 'morning')
        self.assertLessEqual(q.visible_units(out), 4000)
        self.assertIn(legal, out)
        self.assertIn(q.clean(draft['items'][0]['text']), out)
        self.assertIn('https://example.org/4', out)

    def test_quote_does_not_repeat_legal_heading(self):
        text = 'Неисполнение решения. Неисполнение решения губернатора, за исключением случаев, предусмотренных статьей 20.5.1 настоящего Кодекса, влечет штраф.'
        quote = q.source_quote(text, 'bill_text')
        self.assertEqual(quote, 'за исключением случаев, предусмотренных статьей 20.5.1 настоящего Кодекса')
        self.assertIn(quote, text)
        self.assertEqual(q.source_quote('Неполный заголовок нормы', 'bill_text'), '')
        self.assertEqual(q.source_quote('Президент объявляет общую или частичную мобилизацию с уведомлением палат.', 'presidential_powers'), 'объявляет общую или частичную мобилизацию')

    def test_production_fallback_integration(self):
        import mobilization_digest as digest
        import mobilization_digest_final as final
        import mobilization_digest_runner as runner
        import mobilization_sources as sources
        q.install(digest, final, sources, runner)
        rows = sources.verified_legal_reference_rows()
        rows += [{
            'source': 'Идите лесом', 'group': 'civil_society', 'trust': 84,
            'title': 'Повестки запасникам',
            'summary': 'Запасники сообщают о повестках для заключения контракта. Обращения поступили из нескольких регионов.',
            'url': 'https://t.me/iditelesom_help/999999',
            'published_utc': '2026-11-01T09:00:00+00:00',
        }]
        evidence = q.merge_evidence(rows, [])
        with patch('requests.post', side_effect=AssertionError('No network in self-test')):
            draft = final.safe_fallback_draft(evidence)
            issues = digest.validate_draft(draft, evidence)
            self.assertEqual(issues, [], issues)
            message = digest.format_message(draft, evidence, 'morning')
        self.assertIn('19.5.5', message)
        self.assertIn('31-ФЗ', message)
        self.assertIn('757', message)
        self.assertIn('контрактная служба', message)
        self.assertIn('https://t.me/iditelesom_help/999999', message)
        self.assertIn('НЕДОСТАТОЧНО ДАННЫХ', message)
        self.assertLessEqual(q.visible_units(message), 4000)
        self.assertEqual(q.enrich_draft(draft, evidence), draft)
        print('Production digest visible characters:', q.visible_units(message))
        print('--- VERIFIED OFFLINE PREVIEW ---\n' + message)



class EditorialDeltaTests(unittest.TestCase):
    def setUp(self):
        import mobilization_editorial as e
        from datetime import timedelta, timezone
        from datetime import datetime
        self.e = e
        self.now = datetime(2026, 12, 6, 9, 28, tzinfo=timezone.utc)
        self.local = self.now.astimezone(timezone(timedelta(hours=11)))
        self.checked = {k: {"state": "reachable", "sampled": 12,
                            "checked_at_utc": self.now.isoformat()} for k in e.REQUIRED}
        self.old = {"status": "ok", "telegram_message_id": 767,
                    "published_at_utc": "2026-12-05T23:12:18+00:00"}
        self.state = {"slots": {"2026-12-06": {"morning": self.old}}}
        self.doc = {"group": "official", "evidence_kind": "verified_primary_document",
                    "url": "https://kremlin.ru/events/president/news/999991",
                    "title": "Указ о военных сборах граждан, пребывающих в запасе",
                    "published_utc": "2026-12-06T06:00:00+00:00"}
        self.report = {"group": "civil_society", "url": "https://t.me/iditelesom_help/999992",
                       "title": "Запасники получили повестки на военные сборы",
                       "published_utc": "2026-12-06T06:15:00+00:00"}

    def render(self, evidence=(), coverage=None, state=None):
        body, record = self.e.build(evidence, self.checked if coverage is None else coverage,
                                    self.state if state is None else state,
                                    "evening", self.now, self.local)
        self.assertEqual(self.e.validate(body, record), [])
        return body, record

    def test_quiet_night_no_mandatory_old_law(self):
        from mobilization_sources import verified_legal_reference_rows
        body, record = self.render(verified_legal_reference_rows())
        self.assertEqual(record["status"], "no_confirmed_change")
        self.assertEqual(record["prior_message_id"], 767)
        self.assertIn("С прошлого выпуска в проверенных источниках", body)
        self.assertNotIn("19.5.5", body)
        self.assertLess(len(self.e.visible_text(body)), 1350)

    def test_source_down_stale_or_zero_and_missing_baseline(self):
        for coverage in ({}, {**self.checked, "official": {"state": "reachable", "sampled": 0}},
                         {**self.checked, "practice": {"state": "reachable", "sampled": 4,
                                                     "checked_at_utc": "2026-12-05T00:00:00Z"}}):
            body, record = self.render(coverage=coverage)
            self.assertEqual(record["status"], "incomplete")
            self.assertNotIn("не нашли подтверждённых", body)
        self.assertEqual(self.render(state={})[1]["status"], "incomplete")
        self.assertEqual(self.render(state={"slots": {"day": {"morning":
            {**self.old, "status": "failed"}}}})[1]["status"], "incomplete")

    def test_official_move_leads_and_qualified(self):
        body, record = self.render([self.doc, self.report])
        self.assertEqual(record["status"], "confirmed_change")
        self.assertLess(body.index(self.doc["title"]), body.index(self.report["title"]))
        self.assertIn("не объявляет новую массовую мобилизацию", body)
        self.assertIn("независимо не подтверждён", body)
        self.assertNotEqual(body, self.render()[0])

    def test_report_not_official_and_proxy_links_rejected(self):
        body, record = self.render([self.report])
        self.assertEqual(record["status"], "no_confirmed_change")
        self.assertIn("независимо не подтверждён", body)
        for url in ("http://kremlin.ru/events/president/news/999991",
                    "https://kremlin.ru.attacker.test/events/president/news/999991",
                    "https://kremlin.ru@attacker.test/events/president/news/999991"):
            self.assertNotIn(self.doc["title"], self.render([{**self.doc, "url": url}])[0])

    def test_not_ordinary_draft_or_stale_law(self):
        for row in [
            {**self.doc, "title": "Законопроект о военных сборах резервистов"},
            {**self.doc, "published_utc": "2026-12-01T10:00:00Z"},
            {**self.doc, "published_utc": "2026-12-07T10:00:00Z"},
            {**self.doc, "evidence_kind": "historical_reference"},
            {**self.report, "title": "Призывнику вручили повестку на срочную службу"},
            {**self.report, "title": "Запасникам: что делать, если пришла повестка?"},
            {**self.report, "title": "Запасники не получили повестки"},
        ]:
            self.assertEqual(self.render([row])[1]["event_urls"], [])

    def test_dedup_known_and_ignore_id_renumbering(self):
        _, old = self.render([self.report])
        self.old["editorial"] = old
        repeat = {**self.report, "id": 29, "url": self.report["url"] + "?utm_source=test"}
        self.assertEqual(self.render([repeat])[1]["event_urls"], [])
        new = {**self.report, "url": self.report["url"] + "3"}
        self.assertEqual(self.render([new])[1]["event_urls"], [new["url"]])

    def test_incomplete_candidates_and_late_item_not_lost(self):
        raw = {**self.doc, "evidence_kind": "candidate_primary_document", "published_utc": None}
        self.assertEqual(self.render([raw])[1]["status"], "incomplete")
        self.old["editorial"] = {"status": "incomplete", "seen": {}}
        late = {**self.doc, "published_utc": "2026-12-05T20:00:00Z"}
        self.assertIn("Ранее опубликовано, найдено при этой проверке", self.render([late])[0])

    def test_overflow_is_carried_and_not_marked_seen_early(self):
        b = {**self.doc, "url": self.doc["url"] + "2"}
        _, record = self.render([self.doc, b])
        self.assertEqual(len(record["queued"]), 1)
        self.assertNotIn(record["queued"][0], record["seen"])
        self.old["editorial"] = record
        self.old["published_at_utc"] = "2026-12-06T08:30:00Z"
        self.assertEqual(self.render([self.doc, b])[1]["event_urls"], record["queued"])

    def test_both_sources_down_still_has_analysis(self):
        from datetime import timedelta
        self.now += timedelta(hours=16)
        self.local += timedelta(hours=16)
        body, record = self.render(coverage={})
        self.assertIn("ограничениях", body)
        self.assertIn("30 ноября", body)
        self.assertIn("независимо не подтверждённый случай", body)
        self.assertIn(self.e.TULA_CASE, record["source_urls"])
        self.assertIn("Что изменит оценку", body)
        self.assertLess(body.index("Что это значит"), body.index("Проверка неполная"))
        self.assertEqual(record["status"], "incomplete")
        self.assertEqual(record["event_urls"], [])
        self.old["editorial"] = record
        later, again = self.render(coverage={})
        # A basis may be linked for the seven-day scale, but is not retold.
        self.assertNotIn("но банк всё же выдал ему заём", later)
        self.assertFalse(again["event_urls"])
        self.assertIn("Что это значит", later)

    def test_partial_coverage_with_actual_post_headline_and_question(self):
        row = {**self.report, "title": "Запасникам приходят уведомления об ограничениях. Действительно ли их ввели?"}
        body, record = self.render([row], coverage={"practice": self.checked["practice"]})
        self.assertIn("Уведомление, решение об ограничении и его фактическое исполнение", body)
        self.assertIn("независимо не подтверждён", body)
        self.assertLess(body.index(row["title"].split(".")[0]), body.index("Проверка неполная"))
        self.assertEqual(record["event_urls"], [row["url"]])
        self.assertEqual(record["status"], "incomplete")
        self.assertNotIn("Действительно ли их ввели?", body)

    def test_recent_context_not_republished_as_new_and_expires(self):
        from datetime import timedelta
        _, first = self.render([self.report])
        self.old["editorial"] = first
        self.old["published_at_utc"] = "2026-12-06T08:30:00Z"
        body, record = self.render(coverage={})
        self.assertIn("За неделю · не новое событие", body)
        self.assertFalse(record["event_urls"])
        self.assertIn(self.report["url"], record["source_urls"])
        self.now += timedelta(days=8)
        self.local += timedelta(days=8)
        body, record = self.render(coverage={})
        self.assertNotIn(self.report["url"], body)
        self.assertFalse(record["recent"])

    def test_gate_rejects_an_outage_only_alert_even_with_legitimate_url(self):
        body, record = self.render(coverage={})
        from hashlib import sha256
        broken = body.replace("<b>Что это значит</b>", "<b>Состояние источников</b>")
        record["body_sha256"] = sha256(broken.encode()).hexdigest()
        self.assertIn("digest_missing_substantive_analysis", self.e.validate(broken, record))

    def test_recovers_old_report_only_after_its_own_feed_recovers(self):
        official = {**self.doc, "published_utc": "2026-12-06T09:00:00Z"}
        report = {**self.report, "published_utc": "2026-12-06T09:30:00Z"}
        from datetime import datetime
        self.now = datetime.fromisoformat("2026-12-06T10:00:00+00:00")
        self.local = self.now.astimezone(self.local.tzinfo)
        self.checked = {k: {**v, "checked_at_utc": self.now.isoformat()} for k,v in self.checked.items()}
        _, first = self.render([official], coverage={"official": self.checked["official"]})
        self.assertEqual(first["status"], "confirmed_change")
        self.assertFalse(first["complete"])
        self.assertEqual(first["event_urls"], [official["url"]])
        self.old["published_at_utc"] = self.now.isoformat()
        self.old["editorial"] = first

        self.now = datetime.fromisoformat("2026-12-06T12:00:00+00:00")
        self.local = self.now.astimezone(self.local.tzinfo)
        self.checked = {k: {**v, "checked_at_utc": self.now.isoformat()} for k,v in self.checked.items()}
        # An unrelated failure must not make every old official document new.
        old_official = {**official, "url": official["url"] + "3"}
        body, second = self.render([official, old_official, report])
        self.assertEqual(second["event_urls"], [report["url"]])
        self.assertIn("Ранее опубликовано, найдено при этой проверке. 06.12.2026 20:30", body)
        self.old["published_at_utc"] = "2026-12-06T11:50:00+00:00"
        self.old["editorial"] = second
        self.assertEqual(self.render([report])[1]["event_urls"], [])

    def test_scale_gray_yellow_and_never_green_on_outage(self):
        from datetime import timedelta
        self.now += timedelta(days=2)
        self.local += timedelta(days=2)
        self.report["published_utc"] = self.now.isoformat()
        body, rec = self.render(coverage={})
        self.assertEqual(rec["assessment"]["level"], "gray")
        self.assertIn("Обстановка · ⚪ Серый", body)
        body, rec = self.render([self.report], coverage={})
        self.assertEqual(rec["assessment"]["level"], "yellow")
        self.assertIn("Обстановка · 🟡 Жёлтый", body)
        self.assertIn(self.report["url"], rec["source_urls"])

    def test_green_requires_three_dates_and_fresh_coverage(self):
        mt = self.state["slots"]
        for day in ("04", "05"):
            mt["2026-12-" + day] = {"morning": {
                "status": "ok", "telegram_message_id": int(day),
                "published_at_utc": f"2026-12-{day}T08:00:00Z",
                "editorial": {"complete": True}}}
        # Move the clock beyond the dated Tula report; preserve three dates.
        from datetime import timedelta
        self.now += timedelta(days=2)
        self.local += timedelta(days=2)
        self.checked = {k: {**v, "checked_at_utc": self.now.isoformat()} for k,v in self.checked.items()}
        _, full = self.render()
        self.assertEqual(full["assessment"]["level"], "green")
        _, thin = self.render(coverage={"official": self.checked["official"]})
        self.assertEqual(thin["assessment"]["level"], "gray")

    def test_orange_red_require_direct_appropriate_act(self):
        red = {**self.doc, "title": "Указ Президента Российской Федерации об объявлении частичной мобилизации"}
        orange = {**self.doc, "title": "Постановление об установлении дополнительных ограничений для граждан, пребывающих в запасе"}
        for row, expected in ((red, "red"), (orange, "orange")):
            body, rec = self.render([row], coverage={})
            self.assertEqual(rec["assessment"]["level"], expected)
            self.assertIn(row["url"], rec["source_urls"])
        fake = {**red, "title": "Указ о внесении изменений в старый указ об объявлении частичной мобилизации"}
        self.assertNotEqual(self.render([fake])[1]["assessment"]["level"], "red")
        negated = {**red, "title": "Президент не объявил новую частичную мобилизацию"}
        self.assertNotEqual(self.render([negated])[1]["assessment"]["level"], "red")
        rumor = {**red, "group": "ru_media", "evidence_kind": "news_report"}
        self.assertNotEqual(self.render([rumor])[1]["assessment"]["level"], "red")
        annual = {**self.doc, "title": "Указ о призыве граждан, пребывающих в запасе, на военные сборы в 2027 году"}
        self.assertIsNone(self.e.signal_grade(self.e.classify(annual,self.now)))

    def test_politics_moves_context_not_color(self):
        for title in ("Переговоры по Украине: обсуждают условия прекращения огня",
                      "Условия переговоров по Донбассу: обсуждаются территориальные уступки",
                      "Президент заявил о достижении целей СВО"):
            row = {**self.doc, "group": "politics", "evidence_kind": "direct_political_feed",
                   "url":"https://www.interfax.ru/world/999999", "title": title}
            body, rec = self.render([row], coverage={})
            self.assertEqual(rec["assessment"]["level"], self.render(coverage={})[1]["assessment"]["level"])
            self.assertEqual(rec["politics_source_url"], "https://interfax.ru/world/999999")
            self.assertIn(title, body)
        self.assertIsNone(self.e.politics_item({**row, "url": "https://example.test/false"}, self.now))
        self.assertIsNone(self.e.politics_item({**row, "evidence_kind": "unknown"}, self.now))
        body, rec = self.render([{**row, "title": "По Украине объявили перемирие"}])
        self.assertIn("Подтверждённое и соблюдаемое соглашение", body)

    def test_dec10_evening_no_recycled_bill_or_rubio(self):
        # Replay the archived slot's coverage/evidence shape, not live sources.
        from datetime import datetime
        from mobilization_sources import verified_legal_reference_rows
        self.now = datetime.fromisoformat("2026-12-09T23:21:49+00:00")
        self.local = self.now.astimezone(self.local.tzinfo)
        rubio = {**self.doc, "group": "politics", "evidence_kind": "direct_political_feed",
                 "url": "https://interfax.ru/world/1134538",
                 "title": "Рубио назвал США единственным возможным посредником в переговорах по Украине",
                 "published_utc": "2026-12-09T21:00:00+00:00"}
        self.old.update(published_at_utc="2026-12-09T22:04:33+00:00",
                        telegram_message_id=796,
                        editorial={"dated_case_used": True, "politics_source_url": rubio["url"]})
        coverage = {"practice": {"state": "reachable", "sampled": 6,
                                 "checked_at_utc": self.now.isoformat()}}
        body, rec = self.render(verified_legal_reference_rows() + [rubio], coverage=coverage)
        self.assertEqual(rec["prior_message_id"], 796)
        self.assertEqual(rec["assessment"]["level"], "gray")
        self.assertEqual(rec["status"], "incomplete")
        self.assertFalse(rec["event_urls"])
        self.assertIsNone(rec["politics_source_url"])
        self.assertNotIn("1322096-8", body)
        self.assertNotIn("Рубио", body)
        self.assertIn("Не удалось проверить ленту Кремля", body)
        self.assertIn("В просмотренных сообщениях о практике не нашли нового случая", body)
        self.assertIn("Новых обязанностей для запасников по этим данным не установлено", body)
        self.assertIn("Открытые сообщения проекта", body)

        late = {**rubio, "url": "https://interfax.ru/world/1134539"}
        shown, rec = self.render([rubio, late], coverage=coverage)
        self.assertEqual(rec["politics_source_url"], late["url"])
        self.assertIn("Ранее опубликовано, найдено при этой проверке", shown)
        self.assertIn("а не объявление договорённости", shown)
        self.assertEqual(rec["assessment"]["level"], "gray")

    def test_political_news_enters_from_direct_feed_and_survives_cap(self):
        import mobilization_sources as sources
        from datetime import datetime, timezone
        from email.utils import format_datetime
        from unittest.mock import Mock
        today = datetime.now(timezone.utc)
        record = ('<rss version="2.0"><channel><title>Test</title><link>https://www.interfax.ru</link>'
                  '<description>Test</description><item><title>Переговоры по Украине: обсуждают перемирие</title>'
                  '<link>https://www.interfax.ru/world/999999</link>'
                  f'<pubDate>{format_datetime(today)}</pubDate></item></channel></rss>')
        response = Mock(content=record.encode())
        with patch.object(sources.requests, "get", return_value=response):
            pol = [r for r in sources.fetch_direct_feeds() if r.get("group") == "politics"]
        self.assertTrue(pol)
        self.assertEqual(pol[0]["evidence_kind"], "direct_political_feed")
        evidence = q.merge_evidence(sources.verified_legal_reference_rows()+pol, [], limit=3)
        self.assertTrue(any(row["group"]=="politics" for row in evidence))

    def test_confirmed_previous_basis_survives_temporary_outage(self):
        red = {**self.doc, "title": "Указ об объявлении частичной мобилизации"}
        _, record = self.render([red])
        self.old["editorial"] = record
        _, retained = self.render(coverage={})
        self.assertEqual(retained["assessment"]["level"], "red")
        self.assertIn(red["url"], retained["source_urls"])

    def test_dec29_regional_and_legal_context_survives_kremlin_outage(self):
        from datetime import datetime
        self.now = datetime.fromisoformat("2026-12-29T12:30:00+00:00")
        self.local = self.now.astimezone(self.local.tzinfo)
        self.old.update(published_at_utc="2026-12-29T00:00:00+00:00", editorial={
            "checked":{"official":False,"practice":True}, "assessment":{"level":"gray"}})
        coverage = {k:{"state":"reachable","sampled":10,"checked_at_utc":self.now.isoformat()}
                    for k in ("practice","regional","regional_reports","legal")}
        region = {"group":"civil_society","evidence_kind":"verified_regional_media",
                  "url":"https://ysia.ru/v-ryady-rezervistov-priglashayut-vstupit-yakutyan-dlya-sozdaniya-mobilnyh-ognevyh-grupp/",
                  "title":"В ряды резервистов приглашают вступить якутян", "published_utc":"2026-12-28T02:26:20+00:00"}
        case = {"group":"civil_society","evidence_kind":"verified_regional_report",
                "url":"https://nevod.info/event/7317","date_precision":"day",
                "title":"Хабаровский край: получена повестка для уточнения данных и мобилизационное предписание",
                "published_utc":"2026-12-29T00:00:00+00:00"}
        law = {"group":"law","evidence_kind":"verified_effective_context",
               "url":"https://www.garant.ru/products/ipo/prime/doc/415381811/",
               "title":"Федеральный закон №399-ФЗ от 16.12.2026", "summary":"С 1 января 2027 года изменяется предельный возраст пребывания в запасе женщин.",
               "published_utc":"2026-12-16T00:00:00+00:00","effective_date":"2027-01-01"}
        case["origin_url"] = "https://t.me/iditelesom_help/999999"
        other = {**case,"url":"https://nevod.info/event/7316", "title":"Татарстан: сообщается об уточнении данных воинского учета"}
        body, rec = self.render([region,case,other,law],coverage=coverage)
        self.assertEqual(rec["assessment"]["level"],"yellow")
        self.assertFalse(rec["complete"])
        self.assertEqual(set(rec["event_urls"]), {case["url"],region["url"].rstrip("/")})
        self.assertIn("Дата публикации не обязательно дата события",body)
        self.assertIn("Мобилизационное предписание и повестка",body)
        self.assertIn(other["url"],rec["queued"])
        self.assertIn("399-ФЗ",body)
        self.assertIn("Проверка неполная: лента Кремля",body)
        self.assertNotIn("не нашли нового случая",body)
        self.assertNotIn("29.12.2026 11:00", body)
        self.old["editorial"] = rec
        self.old["published_at_utc"] = "2026-12-29T12:00:00+00:00"
        new = {**case,"url":"https://nevod.info/event/7319"}
        body, second = self.render([region,case,law,new],coverage=coverage)
        self.assertEqual(second["event_urls"],[new["url"]])
        self.assertNotIn("399-ФЗ",body)
        self.assertNotIn("Ранее опубликовано, найдено при этой проверке. Публикация 29",body)

    def test_only_context_not_mobilization_and_unverified_domains(self):
        from datetime import timedelta
        self.now += timedelta(days=5)
        self.local += timedelta(days=5)
        row = {"group":"civil_society","evidence_kind":"verified_regional_report",
               "url":"https://nevod.info/event/999991", "title":"В ходе проверки воинского учета новым гражданам вручили повестки",
               "date_precision":"day","published_utc":self.now.isoformat()}
        body,rec = self.render([row],coverage={})
        self.assertEqual(rec["assessment"]["level"],"gray")
        self.assertIn(row["url"],rec["event_urls"])
        self.assertFalse(self.e.classify({**row,"url":"https://nevod.info.attacker.test/event/1"},self.now))
        self.assertFalse(self.e.classify({**row,"evidence_kind":"news_report"},self.now))
        self.assertFalse(self.e.classify({**row,"evidence_kind":"verified_regional_media", "url":"https://ysia.ru/example", "title":"Призывнику вручили повестку на срочную службу"},self.now))

    def test_nevod_collector_verifies_article_and_uses_report_date(self):
        import mobilization_context_sources as context
        from unittest.mock import Mock
        from datetime import datetime
        now = datetime.fromisoformat("2026-12-29T12:00:00+00:00")
        url="https://nevod.info/event/999999"
        page='<script type="application/ld+json">{"@type":"Article","mainEntityOfPage":"'+url+'","datePublished":"2026-12-29"}</script><p class="nw-text">Житель получил мобилизационное предписание при визите для уточнения данных.</p>'
        with patch.object(context,"_get",return_value=Mock(text=page)):
            row=context._nevod_article(url,now)
            self.assertEqual(row["date_role"],"report")
            self.assertEqual(row["date_precision"],"day")
        with patch.object(context,"_get",return_value=Mock(text=page.replace(url,"https://nevod.info/event/2"))):
            self.assertIsNone(context._nevod_article(url,now))

    def test_primary_article_read_conflicting_date_rejected(self):
        import mobilization_sources as sources
        from unittest.mock import Mock
        raw = {**self.doc, "published_utc": None, "evidence_kind": "candidate_primary_document"}
        mocked = Mock(url=raw["url"], text=(
            '<meta property="article:published_time" content="2026-12-06T06:00:00+00:00">'
            '<h1>Указ о военных сборах граждан, пребывающих в запасе</h1>'
            '<time datetime="2026-12-06T07:00:00+00:00"></time>'))
        with patch.object(sources.requests, "get", return_value=mocked):
            self.assertEqual(sources._verify_kremlin_article(raw)["evidence_kind"], "verified_primary_document")
            mocked.text = mocked.text.replace("<h1>", '<meta property="article:published_time" content="2026-12-06T08:00:00+00:00"><h1>')
            self.assertEqual(sources._verify_kremlin_article(raw)["evidence_kind"], "candidate_primary_document")

    def test_late_schedule_cannot_take_a_different_slot(self):
        import os
        from datetime import datetime
        from contextlib import redirect_stdout
        from io import StringIO
        import hardened_digest as entry

        utc = lambda value: datetime.fromisoformat(value + "+00:00")
        evening = "7,37 8,9,10,11 * * *"
        morning = "7 2,3,4,5,6,7 * * *"
        for schedule, expected, time, allowed in (
            (evening, "evening", "2026-12-09T23:19:50", False),  # #797 delayed to 10:19 local
            (morning, "morning", "2026-12-10T08:30:00", False),  # 19:30 local
            (evening, "evening", "2026-12-10T07:59:59", False),
            (evening, "evening", "2026-12-10T08:00:00", True),
            (morning, "morning", "2026-12-10T20:59:59", False),
            (morning, "morning", "2026-12-10T21:00:00", True),
        ):
            with self.subTest(schedule=schedule, time=time), patch.dict(os.environ, {
                    "DIGEST_SCHEDULE": schedule, "DIGEST_MODE": "", "DIGEST_DRY_RUN": "0"}):
                at = utc(time).astimezone(self.local.tzinfo)
                self.assertEqual(entry.resolved_mode(now_local=at), expected)
                self.assertEqual(entry.in_publication_window(expected, at), allowed)
                with patch.object(entry.telegram_health, "check_telegram",
                                  return_value={"status": "healthy"}) as health, \
                     patch.object(entry.telegram_health, "write_status"), \
                     patch.object(q, "install"), patch.object(entry.final, "main") as publish, \
                     redirect_stdout(StringIO()):
                    entry.main(now_local=at)
                self.assertEqual(publish.called, allowed)
                self.assertEqual(health.called, allowed)

    def test_real_entrypoint_dry_run_and_mocked_live_readback(self):
        import json
        import os
        from datetime import datetime
        from unittest.mock import Mock
        import hardened_digest as entry
        import mobilization_digest_final as final
        import mobilization_sources as sources
        import mobilization_digest as digest
        import telegram_health
        from contextlib import redirect_stdout
        from io import StringIO

        def send(body):
            return {"result": {"message_id": 888, "text": self.e.visible_text(body)}}
        now = Mock()
        now.now.side_effect = lambda tz: self.now.astimezone(tz)
        with patch.object(q, "install"), patch.object(final, "datetime", now), \
             patch.object(sources, "KREMLIN_STATUS", self.checked["official"]), \
             patch.object(sources, "IDITELESOM_STATUS", self.checked["practice"]), \
             patch.object(digest, "load_state", return_value=self.state), \
             patch.object(digest, "save_state") as save, \
             patch.object(sources, "collect_editorial_evidence", return_value=[self.doc]), \
             patch.object(digest, "send_telegram", side_effect=send) as sender, \
             patch.object(digest, "openrouter", side_effect=AssertionError("not a publication dependency")), \
             patch.object(telegram_health, "check_telegram", return_value={"status": "healthy"}), \
             patch.object(telegram_health, "write_status"), redirect_stdout(StringIO()):
            with patch.dict(os.environ, {"DIGEST_DRY_RUN": "1", "DIGEST_MODE": "evening",
                                        "GITHUB_EVENT_NAME": "workflow_dispatch"}):
                self.assertEqual(entry.main(now_local=self.local), 0)
                sender.assert_not_called()
                save.assert_not_called()
            with patch.dict(os.environ, {"DIGEST_DRY_RUN": "0", "DIGEST_MODE": "evening",
                                        "GITHUB_EVENT_NAME": "workflow_dispatch"}):
                self.assertEqual(entry.main(now_local=self.local), 0)
                self.assertEqual(entry.main(now_local=self.local), 0)
                sender.assert_called_once()
                save.assert_called_once()
            record = save.call_args.args[0]["slots"]["2026-12-06"]["evening"]
            self.assertEqual(record["telegram_message_id"], 888)
            self.assertTrue(record["editorial"]["telegram_readback_exact"])
            self.assertEqual(record["editorial"]["status"], "confirmed_change")

if __name__ == '__main__':
    unittest.main(verbosity=2)
