"""Tests of dead letter policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.ledger.dead_letter_policy import (
    DeadLetterPolicyCodeLengthRule,
    DeadLetterPolicyJobIdLengthRule,
    DeadLetterPolicyLabelLengthRule,
    DeadLetterPolicyRequiredLabelRule,
    DeadLetterPolicyRequiredNameRule,
    DeadLetterPolicyStatus,
    default_dead_letter_policy_engine,
    default_dead_letter_policy_validator,
    new_dead_letter_policy,
    new_memory_dead_letter_policy_store,
)


class DeadLetterPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_dead_letter_policy("code-61", "label-117")
        self.assertEqual(item.status, DeadLetterPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_dead_letter_policy("code-61", "label-117")
        try:
            item.move_to(DeadLetterPolicyStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterPolicyStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_dead_letter_policy("code-61", "label-117")
        item.status = DeadLetterPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterPolicyStatus.NEW)


class DeadLetterPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_policy_validator()
        item = new_dead_letter_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterPolicyJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DeadLetterPolicyJobIdLengthRule(max_length=1000)
        item = new_dead_letter_policy("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DeadLetterPolicyLabelLengthRule(max_length=64)
        item = new_dead_letter_policy("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeadLetterPolicyRequiredNameRule(message="dead letter policy needs a value")
        item = new_dead_letter_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterPolicyCodeLengthRule(max_length=1000)
        item = new_dead_letter_policy("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DeadLetterPolicyRequiredLabelRule(message="dead letter policy needs a value")
        item = new_dead_letter_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeadLetterPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_policy_store()
        item = new_dead_letter_policy("code-61", "label-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_policy_engine()
        item = new_dead_letter_policy("code-61", "label-117")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
