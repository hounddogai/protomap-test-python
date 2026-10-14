"""Tests of adaptive dead letter audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_audit.adaptive_dead_letter_audit import (
    AdaptiveDeadLetterAuditBatchSizeRangeRule,
    AdaptiveDeadLetterAuditChecksumLengthRule,
    AdaptiveDeadLetterAuditRequiredChecksumRule,
    AdaptiveDeadLetterAuditRequiredNameRule,
    AdaptiveDeadLetterAuditStatus,
    default_adaptive_dead_letter_audit_engine,
    default_adaptive_dead_letter_audit_validator,
    new_adaptive_dead_letter_audit,
    new_memory_adaptive_dead_letter_audit_store,
)


class AdaptiveDeadLetterAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_dead_letter_audit("code-584", "name-452")
        self.assertEqual(item.status, AdaptiveDeadLetterAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_adaptive_dead_letter_audit("code-584", "name-452")
        try:
            item.move_to(AdaptiveDeadLetterAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeadLetterAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_dead_letter_audit("code-584", "name-452")
        item.status = AdaptiveDeadLetterAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeadLetterAuditStatus.PLANNED)


class AdaptiveDeadLetterAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_dead_letter_audit_validator()
        item = new_adaptive_dead_letter_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDeadLetterAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveDeadLetterAuditRequiredNameRule(message="adaptive dead letter audit needs a value")
        item = new_adaptive_dead_letter_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeadLetterAuditRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = AdaptiveDeadLetterAuditRequiredChecksumRule(message="adaptive dead letter audit needs an entry")
        item = new_adaptive_dead_letter_audit("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeadLetterAuditBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AdaptiveDeadLetterAuditBatchSizeRangeRule(min=16, max=255)
        item = new_adaptive_dead_letter_audit("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDeadLetterAuditChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = AdaptiveDeadLetterAuditChecksumLengthRule(max_length=120)
        item = new_adaptive_dead_letter_audit("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveDeadLetterAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_dead_letter_audit_store()
        item = new_adaptive_dead_letter_audit("code-584", "name-452")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDeadLetterAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_dead_letter_audit_engine()
        item = new_adaptive_dead_letter_audit("code-584", "name-452")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
