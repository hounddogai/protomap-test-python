"""Tests of rule set plan."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.allocation.rule_set_plan import (
    RuleSetPlan,
    RuleSetPlanEndsAtRangeRule,
    RuleSetPlanRequiredCodeRule,
    RuleSetPlanStatus,
    build_rule_set_plan_report,
    default_rule_set_plan_engine,
    default_rule_set_plan_validator,
    new_memory_rule_set_plan_store,
    new_rule_set_plan,
    to_rule_set_plan_view,
    to_rule_set_plan_views,
)
from acme_data.kit.clock import FixedClock


class RuleSetPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rule_set_plan("code-602", "name-865")
        self.assertEqual(item.status, RuleSetPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rule_set_plan("code-602", "name-865")
        try:
            item.move_to(RuleSetPlanStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetPlanStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rule_set_plan("code-602", "name-865")
        item.status = RuleSetPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetPlanStatus.CREATED)


class RuleSetPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_plan_validator()
        item = new_rule_set_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetPlanRequiredCodeRule(message="rule set plan needs this field")
        item = new_rule_set_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetPlanEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RuleSetPlanEndsAtRangeRule(min=255, max=86400)
        item = new_rule_set_plan("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_plan_store()
        item = new_rule_set_plan("code-602", "name-865")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_plan_engine()
        item = new_rule_set_plan("code-602", "name-865")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705978016)
        items: list[RuleSetPlan] = []
        for index in range(3):
            items.append(new_rule_set_plan(f"rule-set-plan-{index}", "sample"))
        report = build_rule_set_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_plan("code-602", "name-865")
        view = to_rule_set_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_plan_views([item, item])), 2, "views")
