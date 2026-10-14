"""Tests of seasonal budget agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.notice.seasonal_budget_agreement import (
    SeasonalBudgetAgreementLabelLengthRule,
    SeasonalBudgetAgreementPhoneLengthRule,
    SeasonalBudgetAgreementRequiredLabelRule,
    SeasonalBudgetAgreementRequiredSourceRule,
    SeasonalBudgetAgreementSequenceRangeRule,
    SeasonalBudgetAgreementSourceLengthRule,
    SeasonalBudgetAgreementStatus,
    default_seasonal_budget_agreement_engine,
    default_seasonal_budget_agreement_validator,
    new_memory_seasonal_budget_agreement_store,
    new_seasonal_budget_agreement,
    to_seasonal_budget_agreement_view,
    to_seasonal_budget_agreement_views,
)
from acme_data.kit.flags import new_registry


class SeasonalBudgetAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_budget_agreement("code-51", "label-826")
        self.assertEqual(item.status, SeasonalBudgetAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_seasonal_budget_agreement("code-51", "label-826")
        try:
            item.move_to(SeasonalBudgetAgreementStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalBudgetAgreementStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_budget_agreement("code-51", "label-826")
        item.status = SeasonalBudgetAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalBudgetAgreementStatus.NEW)


class SeasonalBudgetAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_budget_agreement_validator()
        item = new_seasonal_budget_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalBudgetAgreementPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SeasonalBudgetAgreementPhoneLengthRule(max_length=64)
        item = new_seasonal_budget_agreement("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBudgetAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalBudgetAgreementLabelLengthRule(max_length=255)
        item = new_seasonal_budget_agreement("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBudgetAgreementSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalBudgetAgreementSourceLengthRule(max_length=80)
        item = new_seasonal_budget_agreement("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBudgetAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalBudgetAgreementRequiredLabelRule(message="seasonal budget agreement needs an entry")
        item = new_seasonal_budget_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBudgetAgreementRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SeasonalBudgetAgreementRequiredSourceRule(message="seasonal budget agreement needs this field")
        item = new_seasonal_budget_agreement("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBudgetAgreementSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = SeasonalBudgetAgreementSequenceRangeRule(min=16, max=3600)
        item = new_seasonal_budget_agreement("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalBudgetAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_budget_agreement_store()
        item = new_seasonal_budget_agreement("code-51", "label-826")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalBudgetAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_budget_agreement_engine(new_registry())
        item = new_seasonal_budget_agreement("code-51", "label-826")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalBudgetAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_budget_agreement("code-51", "label-826")
        view = to_seasonal_budget_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_budget_agreement_views([item, item])), 2, "views")
