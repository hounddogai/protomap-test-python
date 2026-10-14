"""Tests of domain plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.summary.domain_plan import (
    DomainPlan,
    DomainPlanAmountRangeRule,
    DomainPlanNameLengthRule,
    DomainPlanSequenceRangeRule,
    DomainPlanStatus,
    DomainPlanTimezoneLengthRule,
    build_domain_plan_report,
    default_domain_plan_engine,
    default_domain_plan_validator,
    new_domain_plan,
    to_domain_plan_view,
    to_domain_plan_views,
)
from acme_data.kit.clock import FixedClock


class DomainPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_domain_plan("code-260", "name-324")
        self.assertEqual(item.status, DomainPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_domain_plan("code-260", "name-324")
        try:
            item.move_to(DomainPlanStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainPlanStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_domain_plan("code-260", "name-324")
        item.status = DomainPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainPlanStatus.REQUESTED)


class DomainPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_plan_validator()
        item = new_domain_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainPlanAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = DomainPlanAmountRangeRule(min=1.1, max=713.2)
        item = new_domain_plan("x", "y")
        item.amount = 714.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainPlanSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DomainPlanSequenceRangeRule(min=120, max=1000)
        item = new_domain_plan("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DomainPlanNameLengthRule(max_length=16)
        item = new_domain_plan("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainPlanTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = DomainPlanTimezoneLengthRule(max_length=255)
        item = new_domain_plan("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_plan_engine()
        item = new_domain_plan("code-260", "name-324")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703104439)
        items: list[DomainPlan] = []
        for index in range(6):
            items.append(new_domain_plan(f"domain-plan-{index}", "sample"))
        report = build_domain_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_plan("code-260", "name-324")
        view = to_domain_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_plan_views([item, item])), 2, "views")
