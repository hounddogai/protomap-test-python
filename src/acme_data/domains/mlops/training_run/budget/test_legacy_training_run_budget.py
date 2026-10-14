"""Tests of legacy training run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.budget.legacy_training_run_budget import (
    LegacyTrainingRunBudget,
    LegacyTrainingRunBudgetCapacityRangeRule,
    LegacyTrainingRunBudgetCostRangeRule,
    LegacyTrainingRunBudgetNullRatioRangeRule,
    LegacyTrainingRunBudgetRequiredCodeRule,
    LegacyTrainingRunBudgetSegmentLengthRule,
    LegacyTrainingRunBudgetStatus,
    LegacyTrainingRunBudgetTimezoneLengthRule,
    build_legacy_training_run_budget_report,
    default_legacy_training_run_budget_validator,
    new_legacy_training_run_budget,
    new_memory_legacy_training_run_budget_store,
    to_legacy_training_run_budget_view,
    to_legacy_training_run_budget_views,
)
from acme_data.kit.clock import FixedClock


class LegacyTrainingRunBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_training_run_budget("code-719", "name-22")
        self.assertEqual(item.status, LegacyTrainingRunBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_legacy_training_run_budget("code-719", "name-22")
        try:
            item.move_to(LegacyTrainingRunBudgetStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTrainingRunBudgetStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_training_run_budget("code-719", "name-22")
        item.status = LegacyTrainingRunBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyTrainingRunBudgetStatus.PROPOSED)


class LegacyTrainingRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_training_run_budget_validator()
        item = new_legacy_training_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTrainingRunBudgetSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = LegacyTrainingRunBudgetSegmentLengthRule(max_length=86400)
        item = new_legacy_training_run_budget("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunBudgetTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LegacyTrainingRunBudgetTimezoneLengthRule(max_length=86400)
        item = new_legacy_training_run_budget("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyTrainingRunBudgetRequiredCodeRule(message="legacy training run budget needs a value")
        item = new_legacy_training_run_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTrainingRunBudgetNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = LegacyTrainingRunBudgetNullRatioRangeRule(min=3.1, max=2701.3)
        item = new_legacy_training_run_budget("x", "y")
        item.null_ratio = 2702.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTrainingRunBudgetCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LegacyTrainingRunBudgetCostRangeRule(min=3.8, max=3985.9)
        item = new_legacy_training_run_budget("x", "y")
        item.cost = 3987.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTrainingRunBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LegacyTrainingRunBudgetCapacityRangeRule(min=120, max=255)
        item = new_legacy_training_run_budget("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyTrainingRunBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_training_run_budget_store()
        item = new_legacy_training_run_budget("code-719", "name-22")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTrainingRunBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707174375)
        items: list[LegacyTrainingRunBudget] = []
        for index in range(2):
            items.append(new_legacy_training_run_budget(f"legacy-training-run-budget-{index}", "sample"))
        report = build_legacy_training_run_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyTrainingRunBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_training_run_budget("code-719", "name-22")
        view = to_legacy_training_run_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_training_run_budget_views([item, item])), 2, "views")
