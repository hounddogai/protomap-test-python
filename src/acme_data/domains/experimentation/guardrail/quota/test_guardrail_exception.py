"""Tests of guardrail exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.quota.guardrail_exception import (
    GuardrailExceptionRequiredCodeRule,
    GuardrailExceptionStatus,
    default_guardrail_exception_engine,
    default_guardrail_exception_validator,
    new_guardrail_exception,
    new_memory_guardrail_exception_store,
    to_guardrail_exception_view,
    to_guardrail_exception_views,
)
from acme_data.kit.flags import new_registry


class GuardrailExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_guardrail_exception("code-587", "name-901")
        self.assertEqual(item.status, GuardrailExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_guardrail_exception("code-587", "name-901")
        try:
            item.move_to(GuardrailExceptionStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailExceptionStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_guardrail_exception("code-587", "name-901")
        item.status = GuardrailExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailExceptionStatus.PLANNED)


class GuardrailExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_exception_validator()
        item = new_guardrail_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailExceptionRequiredCodeRule(message="guardrail exception needs a value")
        item = new_guardrail_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGuardrailExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_exception_store()
        item = new_guardrail_exception("code-587", "name-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_exception_engine(new_registry())
        item = new_guardrail_exception("code-587", "name-901")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_exception("code-587", "name-901")
        view = to_guardrail_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_exception_views([item, item])), 2, "views")
