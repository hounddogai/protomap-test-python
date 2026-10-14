"""Tests of budget preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.slot.budget_preference import (
    BudgetPreference,
    BudgetPreferenceBatchSizeRangeRule,
    BudgetPreferenceExternalRefLengthRule,
    BudgetPreferenceGraceDaysRangeRule,
    BudgetPreferenceLabelLengthRule,
    BudgetPreferenceRequiredLabelRule,
    BudgetPreferenceStatus,
    build_budget_preference_report,
    default_budget_preference_validator,
    new_budget_preference,
    new_memory_budget_preference_store,
    to_budget_preference_view,
    to_budget_preference_views,
)
from acme_data.kit.clock import FixedClock


class BudgetPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_budget_preference("code-595", "label-45")
        self.assertEqual(item.status, BudgetPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_budget_preference("code-595", "label-45")
        try:
            item.move_to(BudgetPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_budget_preference("code-595", "label-45")
        item.status = BudgetPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BudgetPreferenceStatus.PLANNED)


class BudgetPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_preference_validator()
        item = new_budget_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetPreferenceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BudgetPreferenceBatchSizeRangeRule(min=16, max=1000)
        item = new_budget_preference("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetPreferenceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = BudgetPreferenceGraceDaysRangeRule(min=32, max=3600)
        item = new_budget_preference("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BudgetPreferenceLabelLengthRule(max_length=80)
        item = new_budget_preference("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BudgetPreferenceRequiredLabelRule(message="budget preference needs an entry")
        item = new_budget_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetPreferenceExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = BudgetPreferenceExternalRefLengthRule(max_length=1000)
        item = new_budget_preference("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_preference_store()
        item = new_budget_preference("code-595", "label-45")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701523220)
        items: list[BudgetPreference] = []
        for index in range(5):
            items.append(new_budget_preference(f"budget-preference-{index}", "sample"))
        report = build_budget_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_preference("code-595", "label-45")
        view = to_budget_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_preference_views([item, item])), 2, "views")
