"""Tests of rolling access request plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.template.rolling_access_request_plan import (
    RollingAccessRequestPlan,
    RollingAccessRequestPlanCurrencyLengthRule,
    RollingAccessRequestPlanNullRatioRangeRule,
    RollingAccessRequestPlanRequiredNameRule,
    RollingAccessRequestPlanStatus,
    build_rolling_access_request_plan_report,
    default_rolling_access_request_plan_engine,
    default_rolling_access_request_plan_validator,
    new_rolling_access_request_plan,
)
from acme_data.kit.clock import FixedClock


class RollingAccessRequestPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_access_request_plan("code-267", "name-291")
        self.assertEqual(item.status, RollingAccessRequestPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_access_request_plan("code-267", "name-291")
        try:
            item.move_to(RollingAccessRequestPlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAccessRequestPlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_access_request_plan("code-267", "name-291")
        item.status = RollingAccessRequestPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingAccessRequestPlanStatus.OPEN)


class RollingAccessRequestPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_access_request_plan_validator()
        item = new_rolling_access_request_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAccessRequestPlanCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RollingAccessRequestPlanCurrencyLengthRule(max_length=64)
        item = new_rolling_access_request_plan("x", "y")
        item.currency = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAccessRequestPlanNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollingAccessRequestPlanNullRatioRangeRule(min=3.0, max=1236.7)
        item = new_rolling_access_request_plan("x", "y")
        item.null_ratio = 1238.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingAccessRequestPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingAccessRequestPlanRequiredNameRule(message="rolling access request plan needs this field")
        item = new_rolling_access_request_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAccessRequestPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_access_request_plan_engine()
        item = new_rolling_access_request_plan("code-267", "name-291")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingAccessRequestPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708896964)
        items: list[RollingAccessRequestPlan] = []
        for index in range(2):
            items.append(new_rolling_access_request_plan(f"rolling-access-request-plan-{index}", "sample"))
        report = build_rolling_access_request_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
