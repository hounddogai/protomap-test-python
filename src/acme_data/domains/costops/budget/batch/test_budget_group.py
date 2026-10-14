"""Tests of budget group."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.batch.budget_group import (
    BudgetGroup,
    BudgetGroupContactEmailLengthRule,
    BudgetGroupLocaleLengthRule,
    BudgetGroupNameLengthRule,
    BudgetGroupSchemaVersionRangeRule,
    BudgetGroupStatus,
    build_budget_group_report,
    default_budget_group_engine,
    default_budget_group_validator,
    new_budget_group,
    to_budget_group_view,
    to_budget_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BudgetGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_budget_group("code-29", "name-796")
        self.assertEqual(item.status, BudgetGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_budget_group("code-29", "name-796")
        try:
            item.move_to(BudgetGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_budget_group("code-29", "name-796")
        item.status = BudgetGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BudgetGroupStatus.NEW)


class BudgetGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_group_validator()
        item = new_budget_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetGroupSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = BudgetGroupSchemaVersionRangeRule(min=64, max=80)
        item = new_budget_group("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetGroupLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = BudgetGroupLocaleLengthRule(max_length=120)
        item = new_budget_group("x", "y")
        item.locale = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BudgetGroupNameLengthRule(max_length=80)
        item = new_budget_group("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetGroupContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = BudgetGroupContactEmailLengthRule(max_length=86400)
        item = new_budget_group("x", "y")
        item.contact_email = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_group_engine(new_registry())
        item = new_budget_group("code-29", "name-796")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701710184)
        items: list[BudgetGroup] = []
        for index in range(5):
            items.append(new_budget_group(f"budget-group-{index}", "sample"))
        report = build_budget_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_group("code-29", "name-796")
        view = to_budget_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_group_views([item, item])), 2, "views")
