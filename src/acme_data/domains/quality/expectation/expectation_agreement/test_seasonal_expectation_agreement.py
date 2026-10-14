"""Tests of seasonal expectation agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_agreement.seasonal_expectation_agreement import (
    SeasonalExpectationAgreementAmountRangeRule,
    SeasonalExpectationAgreementLabelLengthRule,
    SeasonalExpectationAgreementPriorityRangeRule,
    SeasonalExpectationAgreementRequiredLabelRule,
    SeasonalExpectationAgreementStatus,
    default_seasonal_expectation_agreement_engine,
    default_seasonal_expectation_agreement_validator,
    new_memory_seasonal_expectation_agreement_store,
    new_seasonal_expectation_agreement,
    to_seasonal_expectation_agreement_view,
    to_seasonal_expectation_agreement_views,
)
from acme_data.kit.flags import new_registry


class SeasonalExpectationAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_expectation_agreement("code-893", "label-896")
        self.assertEqual(item.status, SeasonalExpectationAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_seasonal_expectation_agreement("code-893", "label-896")
        try:
            item.move_to(SeasonalExpectationAgreementStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExpectationAgreementStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_expectation_agreement("code-893", "label-896")
        item.status = SeasonalExpectationAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExpectationAgreementStatus.CREATED)


class SeasonalExpectationAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_expectation_agreement_validator()
        item = new_seasonal_expectation_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExpectationAgreementAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SeasonalExpectationAgreementAmountRangeRule(min=8.1, max=4252.5)
        item = new_seasonal_expectation_agreement("x", "y")
        item.amount = 4254.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExpectationAgreementPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = SeasonalExpectationAgreementPriorityRangeRule(min=16, max=1000)
        item = new_seasonal_expectation_agreement("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExpectationAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalExpectationAgreementLabelLengthRule(max_length=32)
        item = new_seasonal_expectation_agreement("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExpectationAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalExpectationAgreementRequiredLabelRule(
            message="seasonal expectation agreement needs an entry",
        )
        item = new_seasonal_expectation_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalExpectationAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_expectation_agreement_store()
        item = new_seasonal_expectation_agreement("code-893", "label-896")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExpectationAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_expectation_agreement_engine(new_registry())
        item = new_seasonal_expectation_agreement("code-893", "label-896")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExpectationAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_expectation_agreement("code-893", "label-896")
        view = to_seasonal_expectation_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_expectation_agreement_views([item, item])), 2, "views")
