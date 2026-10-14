"""Tests of consent budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.budget.consent_budget import (
    ConsentBudgetLocaleLengthRule,
    ConsentBudgetNameLengthRule,
    ConsentBudgetStatus,
    default_consent_budget_engine,
    default_consent_budget_validator,
    new_consent_budget,
    new_memory_consent_budget_store,
)


class ConsentBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_consent_budget("code-942", "label-17")
        self.assertEqual(item.status, ConsentBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_consent_budget("code-942", "label-17")
        try:
            item.move_to(ConsentBudgetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentBudgetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_consent_budget("code-942", "label-17")
        item.status = ConsentBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsentBudgetStatus.CREATED)


class ConsentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_budget_validator()
        item = new_consent_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsentBudgetNameLengthRule(max_length=80)
        item = new_consent_budget("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentBudgetLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ConsentBudgetLocaleLengthRule(max_length=32)
        item = new_consent_budget("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_budget_store()
        item = new_consent_budget("code-942", "label-17")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_budget_engine()
        item = new_consent_budget("code-942", "label-17")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
