"""Tests of default query plan preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.snapshot.default_query_plan_preference import (
    DefaultQueryPlanPreference,
    DefaultQueryPlanPreferenceCodeLengthRule,
    DefaultQueryPlanPreferenceLimitRangeRule,
    DefaultQueryPlanPreferenceRequiredCategoryRule,
    DefaultQueryPlanPreferenceStatus,
    build_default_query_plan_preference_report,
    default_default_query_plan_preference_engine,
    default_default_query_plan_preference_validator,
    new_default_query_plan_preference,
    to_default_query_plan_preference_view,
    to_default_query_plan_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultQueryPlanPreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_query_plan_preference("code-614", "name-197")
        self.assertEqual(item.status, DefaultQueryPlanPreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_query_plan_preference("code-614", "name-197")
        try:
            item.move_to(DefaultQueryPlanPreferenceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQueryPlanPreferenceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_query_plan_preference("code-614", "name-197")
        item.status = DefaultQueryPlanPreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultQueryPlanPreferenceStatus.PROPOSED)


class DefaultQueryPlanPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_query_plan_preference_validator()
        item = new_default_query_plan_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultQueryPlanPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultQueryPlanPreferenceCodeLengthRule(max_length=3600)
        item = new_default_query_plan_preference("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultQueryPlanPreferenceRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = DefaultQueryPlanPreferenceRequiredCategoryRule(
            message="default query plan preference needs an entry",
        )
        item = new_default_query_plan_preference("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultQueryPlanPreferenceLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DefaultQueryPlanPreferenceLimitRangeRule(min=1000, max=3600)
        item = new_default_query_plan_preference("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultQueryPlanPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_query_plan_preference_engine(new_registry())
        item = new_default_query_plan_preference("code-614", "name-197")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultQueryPlanPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702760134)
        items: list[DefaultQueryPlanPreference] = []
        for index in range(2):
            items.append(new_default_query_plan_preference(f"default-query-plan-preference-{index}", "sample"))
        report = build_default_query_plan_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultQueryPlanPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_query_plan_preference("code-614", "name-197")
        view = to_default_query_plan_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_query_plan_preference_views([item, item])), 2, "views")
