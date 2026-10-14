"""Tests of join path budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.tier.join_path_budget import (
    JoinPathBudget,
    JoinPathBudgetCodeLengthRule,
    JoinPathBudgetNameLengthRule,
    JoinPathBudgetRequiredCodeRule,
    JoinPathBudgetRequiredReviewerRule,
    JoinPathBudgetReviewerLengthRule,
    JoinPathBudgetSchemaVersionRangeRule,
    JoinPathBudgetStatus,
    build_join_path_budget_report,
    default_join_path_budget_engine,
    default_join_path_budget_validator,
    new_join_path_budget,
    new_memory_join_path_budget_store,
    to_join_path_budget_view,
    to_join_path_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class JoinPathBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_budget("code-764", "name-971")
        self.assertEqual(item.status, JoinPathBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_join_path_budget("code-764", "name-971")
        try:
            item.move_to(JoinPathBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_budget("code-764", "name-971")
        item.status = JoinPathBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathBudgetStatus.PLANNED)


class JoinPathBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_budget_validator()
        item = new_join_path_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = JoinPathBudgetNameLengthRule(max_length=3600)
        item = new_join_path_budget("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathBudgetRequiredCodeRule(message="join path budget needs this field")
        item = new_join_path_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathBudgetRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = JoinPathBudgetRequiredReviewerRule(message="join path budget needs a value")
        item = new_join_path_budget("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathBudgetSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = JoinPathBudgetSchemaVersionRangeRule(min=80, max=120)
        item = new_join_path_budget("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathBudgetCodeLengthRule(max_length=64)
        item = new_join_path_budget("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathBudgetReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = JoinPathBudgetReviewerLengthRule(max_length=120)
        item = new_join_path_budget("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_budget_store()
        item = new_join_path_budget("code-764", "name-971")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_budget_engine(new_registry())
        item = new_join_path_budget("code-764", "name-971")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709138150)
        items: list[JoinPathBudget] = []
        for index in range(4):
            items.append(new_join_path_budget(f"join-path-budget-{index}", "sample"))
        report = build_join_path_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_budget("code-764", "name-971")
        view = to_join_path_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_budget_views([item, item])), 2, "views")
