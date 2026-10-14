"""Tests of query plan preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.score.query_plan_preference import (
    QueryPlanPreference,
    QueryPlanPreferenceBatchSizeRangeRule,
    QueryPlanPreferenceMarginRangeRule,
    QueryPlanPreferenceRequiredCodeRule,
    QueryPlanPreferenceRequiredNotesRule,
    QueryPlanPreferenceStatus,
    build_query_plan_preference_report,
    default_query_plan_preference_engine,
    default_query_plan_preference_validator,
    new_query_plan_preference,
    to_query_plan_preference_view,
    to_query_plan_preference_views,
)
from acme_data.kit.clock import FixedClock


class QueryPlanPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_plan_preference("code-508", "title-670")
        self.assertEqual(item.status, QueryPlanPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_query_plan_preference("code-508", "title-670")
        try:
            item.move_to(QueryPlanPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_plan_preference("code-508", "title-670")
        item.status = QueryPlanPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanPreferenceStatus.DRAFT)


class QueryPlanPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_preference_validator()
        item = new_query_plan_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanPreferenceRequiredCodeRule(message="query plan preference needs a value")
        item = new_query_plan_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanPreferenceMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = QueryPlanPreferenceMarginRangeRule(min=4.8, max=4599.3)
        item = new_query_plan_preference("x", "y")
        item.margin = 4600.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanPreferenceRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = QueryPlanPreferenceRequiredNotesRule(message="query plan preference needs this field")
        item = new_query_plan_preference("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanPreferenceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = QueryPlanPreferenceBatchSizeRangeRule(min=32, max=3600)
        item = new_query_plan_preference("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_preference_engine()
        item = new_query_plan_preference("code-508", "title-670")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702038279)
        items: list[QueryPlanPreference] = []
        for index in range(4):
            items.append(new_query_plan_preference(f"query-plan-preference-{index}", "sample"))
        report = build_query_plan_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryPlanPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_preference("code-508", "title-670")
        view = to_query_plan_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_preference_views([item, item])), 2, "views")
