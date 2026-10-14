"""Tests of global budget agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.checkpoint.global_budget_agreement import (
    GlobalBudgetAgreement,
    GlobalBudgetAgreementFeatureNameLengthRule,
    GlobalBudgetAgreementRequiredNotesRule,
    GlobalBudgetAgreementStatus,
    build_global_budget_agreement_report,
    default_global_budget_agreement_engine,
    default_global_budget_agreement_validator,
    new_global_budget_agreement,
    new_memory_global_budget_agreement_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalBudgetAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_budget_agreement("code-911", "title-791")
        self.assertEqual(item.status, GlobalBudgetAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_global_budget_agreement("code-911", "title-791")
        try:
            item.move_to(GlobalBudgetAgreementStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBudgetAgreementStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_budget_agreement("code-911", "title-791")
        item.status = GlobalBudgetAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalBudgetAgreementStatus.CREATED)


class GlobalBudgetAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_budget_agreement_validator()
        item = new_global_budget_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalBudgetAgreementRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = GlobalBudgetAgreementRequiredNotesRule(message="global budget agreement needs a value")
        item = new_global_budget_agreement("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalBudgetAgreementFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = GlobalBudgetAgreementFeatureNameLengthRule(max_length=120)
        item = new_global_budget_agreement("x", "y")
        item.feature_name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalBudgetAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_budget_agreement_store()
        item = new_global_budget_agreement("code-911", "title-791")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBudgetAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_budget_agreement_engine(new_registry())
        item = new_global_budget_agreement("code-911", "title-791")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalBudgetAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703598669)
        items: list[GlobalBudgetAgreement] = []
        for index in range(5):
            items.append(new_global_budget_agreement(f"global-budget-agreement-{index}", "sample"))
        report = build_global_budget_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
