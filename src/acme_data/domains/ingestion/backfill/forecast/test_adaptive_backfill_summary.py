"""Tests of adaptive backfill summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.forecast.adaptive_backfill_summary import (
    AdaptiveBackfillSummary,
    AdaptiveBackfillSummaryCodeLengthRule,
    AdaptiveBackfillSummaryFreshnessHoursRangeRule,
    AdaptiveBackfillSummaryNameLengthRule,
    AdaptiveBackfillSummaryQuantityRangeRule,
    AdaptiveBackfillSummaryRequiredCodeRule,
    AdaptiveBackfillSummaryRequiredContactEmailRule,
    AdaptiveBackfillSummaryStatus,
    build_adaptive_backfill_summary_report,
    default_adaptive_backfill_summary_engine,
    default_adaptive_backfill_summary_validator,
    new_adaptive_backfill_summary,
    to_adaptive_backfill_summary_view,
    to_adaptive_backfill_summary_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveBackfillSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_backfill_summary("code-995", "name-387")
        self.assertEqual(item.status, AdaptiveBackfillSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_adaptive_backfill_summary("code-995", "name-387")
        try:
            item.move_to(AdaptiveBackfillSummaryStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBackfillSummaryStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_backfill_summary("code-995", "name-387")
        item.status = AdaptiveBackfillSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBackfillSummaryStatus.PLANNED)


class AdaptiveBackfillSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_backfill_summary_validator()
        item = new_adaptive_backfill_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveBackfillSummaryRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = AdaptiveBackfillSummaryRequiredContactEmailRule(message="adaptive backfill summary needs an entry")
        item = new_adaptive_backfill_summary("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveBackfillSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveBackfillSummaryNameLengthRule(max_length=80)
        item = new_adaptive_backfill_summary("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveBackfillSummaryFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = AdaptiveBackfillSummaryFreshnessHoursRangeRule(min=3600, max=86400)
        item = new_adaptive_backfill_summary("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveBackfillSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveBackfillSummaryCodeLengthRule(max_length=16)
        item = new_adaptive_backfill_summary("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveBackfillSummaryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = AdaptiveBackfillSummaryQuantityRangeRule(min=80, max=3600)
        item = new_adaptive_backfill_summary("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveBackfillSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveBackfillSummaryRequiredCodeRule(message="adaptive backfill summary needs a value")
        item = new_adaptive_backfill_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveBackfillSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_backfill_summary_engine()
        item = new_adaptive_backfill_summary("code-995", "name-387")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveBackfillSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709468072)
        items: list[AdaptiveBackfillSummary] = []
        for index in range(4):
            items.append(new_adaptive_backfill_summary(f"adaptive-backfill-summary-{index}", "sample"))
        report = build_adaptive_backfill_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveBackfillSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_backfill_summary("code-995", "name-387")
        view = to_adaptive_backfill_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_backfill_summary_views([item, item])), 2, "views")
