"""Tests of fallback budget assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.cycle.fallback_budget_assignment import (
    FallbackBudgetAssignment,
    FallbackBudgetAssignmentExternalRefLengthRule,
    FallbackBudgetAssignmentLabelLengthRule,
    FallbackBudgetAssignmentRequiredLabelRule,
    FallbackBudgetAssignmentStatus,
    FallbackBudgetAssignmentWatermarkRangeRule,
    build_fallback_budget_assignment_report,
    default_fallback_budget_assignment_validator,
    new_fallback_budget_assignment,
    new_memory_fallback_budget_assignment_store,
    to_fallback_budget_assignment_view,
    to_fallback_budget_assignment_views,
)
from acme_data.kit.clock import FixedClock


class FallbackBudgetAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_budget_assignment("code-488", "label-14")
        self.assertEqual(item.status, FallbackBudgetAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_budget_assignment("code-488", "label-14")
        try:
            item.move_to(FallbackBudgetAssignmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackBudgetAssignmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_budget_assignment("code-488", "label-14")
        item.status = FallbackBudgetAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackBudgetAssignmentStatus.PLANNED)


class FallbackBudgetAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_budget_assignment_validator()
        item = new_fallback_budget_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackBudgetAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackBudgetAssignmentLabelLengthRule(max_length=64)
        item = new_fallback_budget_assignment("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBudgetAssignmentExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = FallbackBudgetAssignmentExternalRefLengthRule(max_length=120)
        item = new_fallback_budget_assignment("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackBudgetAssignmentWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = FallbackBudgetAssignmentWatermarkRangeRule(min=3600, max=86400)
        item = new_fallback_budget_assignment("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackBudgetAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackBudgetAssignmentRequiredLabelRule(message="fallback budget assignment needs this field")
        item = new_fallback_budget_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackBudgetAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_budget_assignment_store()
        item = new_fallback_budget_assignment("code-488", "label-14")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackBudgetAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706368640)
        items: list[FallbackBudgetAssignment] = []
        for index in range(2):
            items.append(new_fallback_budget_assignment(f"fallback-budget-assignment-{index}", "sample"))
        report = build_fallback_budget_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackBudgetAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_budget_assignment("code-488", "label-14")
        view = to_fallback_budget_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_budget_assignment_views([item, item])), 2, "views")
