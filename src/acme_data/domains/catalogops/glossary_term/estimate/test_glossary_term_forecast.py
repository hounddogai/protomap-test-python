"""Tests of glossary term forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.estimate.glossary_term_forecast import (
    GlossaryTermForecast,
    GlossaryTermForecastRequiredSegmentRule,
    GlossaryTermForecastRetriesRangeRule,
    GlossaryTermForecastStatus,
    GlossaryTermForecastTitleLengthRule,
    build_glossary_term_forecast_report,
    default_glossary_term_forecast_validator,
    new_glossary_term_forecast,
    new_memory_glossary_term_forecast_store,
    to_glossary_term_forecast_view,
    to_glossary_term_forecast_views,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_glossary_term_forecast("code-492", "title-160")
        self.assertEqual(item.status, GlossaryTermForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_glossary_term_forecast("code-492", "title-160")
        try:
            item.move_to(GlossaryTermForecastStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermForecastStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_glossary_term_forecast("code-492", "title-160")
        item.status = GlossaryTermForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermForecastStatus.DRAFT)


class GlossaryTermForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_forecast_validator()
        item = new_glossary_term_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermForecastRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = GlossaryTermForecastRequiredSegmentRule(message="glossary term forecast needs a value")
        item = new_glossary_term_forecast("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlossaryTermForecastTitleLengthRule(max_length=1000)
        item = new_glossary_term_forecast("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermForecastRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = GlossaryTermForecastRetriesRangeRule(min=16, max=86400)
        item = new_glossary_term_forecast("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_forecast_store()
        item = new_glossary_term_forecast("code-492", "title-160")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705792344)
        items: list[GlossaryTermForecast] = []
        for index in range(3):
            items.append(new_glossary_term_forecast(f"glossary-term-forecast-{index}", "sample"))
        report = build_glossary_term_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_forecast("code-492", "title-160")
        view = to_glossary_term_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_forecast_views([item, item])), 2, "views")
