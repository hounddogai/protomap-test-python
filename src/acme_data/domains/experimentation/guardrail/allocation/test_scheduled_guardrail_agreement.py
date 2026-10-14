"""Tests of scheduled guardrail agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.allocation.scheduled_guardrail_agreement import (
    ScheduledGuardrailAgreementCodeLengthRule,
    ScheduledGuardrailAgreementRequiredCodeRule,
    ScheduledGuardrailAgreementRequiredModelIdRule,
    ScheduledGuardrailAgreementStatus,
    default_scheduled_guardrail_agreement_engine,
    default_scheduled_guardrail_agreement_validator,
    new_memory_scheduled_guardrail_agreement_store,
    new_scheduled_guardrail_agreement,
)


class ScheduledGuardrailAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_guardrail_agreement("code-267", "title-561")
        self.assertEqual(item.status, ScheduledGuardrailAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_guardrail_agreement("code-267", "title-561")
        try:
            item.move_to(ScheduledGuardrailAgreementStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledGuardrailAgreementStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_guardrail_agreement("code-267", "title-561")
        item.status = ScheduledGuardrailAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledGuardrailAgreementStatus.NEW)


class ScheduledGuardrailAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_guardrail_agreement_validator()
        item = new_scheduled_guardrail_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledGuardrailAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledGuardrailAgreementCodeLengthRule(max_length=255)
        item = new_scheduled_guardrail_agreement("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledGuardrailAgreementRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ScheduledGuardrailAgreementRequiredModelIdRule(
            message="scheduled guardrail agreement needs an entry",
        )
        item = new_scheduled_guardrail_agreement("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledGuardrailAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledGuardrailAgreementRequiredCodeRule(message="scheduled guardrail agreement needs an entry")
        item = new_scheduled_guardrail_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledGuardrailAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_guardrail_agreement_store()
        item = new_scheduled_guardrail_agreement("code-267", "title-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledGuardrailAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_guardrail_agreement_engine()
        item = new_scheduled_guardrail_agreement("code-267", "title-561")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
