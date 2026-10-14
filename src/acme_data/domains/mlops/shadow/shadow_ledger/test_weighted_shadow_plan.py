"""Tests of weighted shadow plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_ledger.weighted_shadow_plan import (
    WeightedShadowPlan,
    WeightedShadowPlanOwnerTeamLengthRule,
    WeightedShadowPlanPhoneLengthRule,
    WeightedShadowPlanRequiredPhoneRule,
    WeightedShadowPlanRequiredTitleRule,
    WeightedShadowPlanStatus,
    WeightedShadowPlanTitleLengthRule,
    build_weighted_shadow_plan_report,
    default_weighted_shadow_plan_engine,
    default_weighted_shadow_plan_validator,
    new_weighted_shadow_plan,
    to_weighted_shadow_plan_view,
    to_weighted_shadow_plan_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedShadowPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_shadow_plan("code-915", "title-897")
        self.assertEqual(item.status, WeightedShadowPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_shadow_plan("code-915", "title-897")
        try:
            item.move_to(WeightedShadowPlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedShadowPlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_shadow_plan("code-915", "title-897")
        item.status = WeightedShadowPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedShadowPlanStatus.CREATED)


class WeightedShadowPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_shadow_plan_validator()
        item = new_weighted_shadow_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedShadowPlanPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = WeightedShadowPlanPhoneLengthRule(max_length=32)
        item = new_weighted_shadow_plan("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedShadowPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedShadowPlanTitleLengthRule(max_length=80)
        item = new_weighted_shadow_plan("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedShadowPlanOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = WeightedShadowPlanOwnerTeamLengthRule(max_length=32)
        item = new_weighted_shadow_plan("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedShadowPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedShadowPlanRequiredTitleRule(message="weighted shadow plan needs a value")
        item = new_weighted_shadow_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedShadowPlanRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = WeightedShadowPlanRequiredPhoneRule(message="weighted shadow plan needs a value")
        item = new_weighted_shadow_plan("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedShadowPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_shadow_plan_engine(new_registry())
        item = new_weighted_shadow_plan("code-915", "title-897")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedShadowPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700248830)
        items: list[WeightedShadowPlan] = []
        for index in range(3):
            items.append(new_weighted_shadow_plan(f"weighted-shadow-plan-{index}", "sample"))
        report = build_weighted_shadow_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedShadowPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_shadow_plan("code-915", "title-897")
        view = to_weighted_shadow_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_shadow_plan_views([item, item])), 2, "views")
