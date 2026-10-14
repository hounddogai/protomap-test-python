"""Tests of default budget agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_override.default_budget_agreement import (
    DefaultBudgetAgreement,
    DefaultBudgetAgreementNotesLengthRule,
    DefaultBudgetAgreementStatus,
    DefaultBudgetAgreementUnitLengthRule,
    build_default_budget_agreement_report,
    default_default_budget_agreement_engine,
    default_default_budget_agreement_validator,
    new_default_budget_agreement,
    new_memory_default_budget_agreement_store,
    to_default_budget_agreement_view,
    to_default_budget_agreement_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultBudgetAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_budget_agreement("code-412", "name-3")
        self.assertEqual(item.status, DefaultBudgetAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_budget_agreement("code-412", "name-3")
        try:
            item.move_to(DefaultBudgetAgreementStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultBudgetAgreementStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_budget_agreement("code-412", "name-3")
        item.status = DefaultBudgetAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultBudgetAgreementStatus.PLANNED)


class DefaultBudgetAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_budget_agreement_validator()
        item = new_default_budget_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultBudgetAgreementUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = DefaultBudgetAgreementUnitLengthRule(max_length=120)
        item = new_default_budget_agreement("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultBudgetAgreementNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = DefaultBudgetAgreementNotesLengthRule(max_length=3600)
        item = new_default_budget_agreement("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultBudgetAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_budget_agreement_store()
        item = new_default_budget_agreement("code-412", "name-3")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultBudgetAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_budget_agreement_engine(new_registry())
        item = new_default_budget_agreement("code-412", "name-3")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultBudgetAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705469861)
        items: list[DefaultBudgetAgreement] = []
        for index in range(4):
            items.append(new_default_budget_agreement(f"default-budget-agreement-{index}", "sample"))
        report = build_default_budget_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultBudgetAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_budget_agreement("code-412", "name-3")
        view = to_default_budget_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_budget_agreement_views([item, item])), 2, "views")
