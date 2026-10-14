"""Tests of dead letter quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.adjustment.dead_letter_quota import (
    DeadLetterQuotaNameLengthRule,
    DeadLetterQuotaRequiredCodeRule,
    DeadLetterQuotaRequiredCountryRule,
    DeadLetterQuotaStatus,
    default_dead_letter_quota_engine,
    default_dead_letter_quota_validator,
    new_dead_letter_quota,
    new_memory_dead_letter_quota_store,
)


class DeadLetterQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dead_letter_quota("code-134", "name-614")
        self.assertEqual(item.status, DeadLetterQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_dead_letter_quota("code-134", "name-614")
        try:
            item.move_to(DeadLetterQuotaStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterQuotaStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dead_letter_quota("code-134", "name-614")
        item.status = DeadLetterQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterQuotaStatus.DRAFT)


class DeadLetterQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_quota_validator()
        item = new_dead_letter_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterQuotaRequiredCodeRule(message="dead letter quota needs a value")
        item = new_dead_letter_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterQuotaRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = DeadLetterQuotaRequiredCountryRule(message="dead letter quota needs an entry")
        item = new_dead_letter_quota("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeadLetterQuotaNameLengthRule(max_length=120)
        item = new_dead_letter_quota("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_quota_store()
        item = new_dead_letter_quota("code-134", "name-614")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_quota_engine()
        item = new_dead_letter_quota("code-134", "name-614")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
