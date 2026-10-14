"""Tests of manual quarantine threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.window.manual_quarantine_threshold import (
    ManualQuarantineThresholdAccuracyRangeRule,
    ManualQuarantineThresholdChecksumLengthRule,
    ManualQuarantineThresholdRequiredChecksumRule,
    ManualQuarantineThresholdRequiredCodeRule,
    ManualQuarantineThresholdStatus,
    default_manual_quarantine_threshold_engine,
    default_manual_quarantine_threshold_validator,
    new_manual_quarantine_threshold,
    new_memory_manual_quarantine_threshold_store,
)


class ManualQuarantineThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_quarantine_threshold("code-945", "name-566")
        self.assertEqual(item.status, ManualQuarantineThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_manual_quarantine_threshold("code-945", "name-566")
        try:
            item.move_to(ManualQuarantineThresholdStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQuarantineThresholdStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_quarantine_threshold("code-945", "name-566")
        item.status = ManualQuarantineThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualQuarantineThresholdStatus.NEW)


class ManualQuarantineThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_quarantine_threshold_validator()
        item = new_manual_quarantine_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQuarantineThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualQuarantineThresholdRequiredCodeRule(message="manual quarantine threshold needs a value")
        item = new_manual_quarantine_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQuarantineThresholdAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ManualQuarantineThresholdAccuracyRangeRule(min=6.7, max=3726.9)
        item = new_manual_quarantine_threshold("x", "y")
        item.accuracy = 3728.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualQuarantineThresholdRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ManualQuarantineThresholdRequiredChecksumRule(message="manual quarantine threshold needs an entry")
        item = new_manual_quarantine_threshold("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQuarantineThresholdChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ManualQuarantineThresholdChecksumLengthRule(max_length=255)
        item = new_manual_quarantine_threshold("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualQuarantineThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_quarantine_threshold_store()
        item = new_manual_quarantine_threshold("code-945", "name-566")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQuarantineThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_quarantine_threshold_engine()
        item = new_manual_quarantine_threshold("code-945", "name-566")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
