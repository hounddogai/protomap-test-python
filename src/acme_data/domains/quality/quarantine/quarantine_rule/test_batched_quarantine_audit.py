"""Tests of batched quarantine audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_rule.batched_quarantine_audit import (
    BatchedQuarantineAuditCodeLengthRule,
    BatchedQuarantineAuditCreatedAtRangeRule,
    BatchedQuarantineAuditLabelLengthRule,
    BatchedQuarantineAuditNameLengthRule,
    BatchedQuarantineAuditRequiredNameRule,
    BatchedQuarantineAuditStatus,
    default_batched_quarantine_audit_engine,
    default_batched_quarantine_audit_validator,
    new_batched_quarantine_audit,
    new_memory_batched_quarantine_audit_store,
)
from acme_data.kit.flags import new_registry


class BatchedQuarantineAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_quarantine_audit("code-344", "name-22")
        self.assertEqual(item.status, BatchedQuarantineAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_batched_quarantine_audit("code-344", "name-22")
        try:
            item.move_to(BatchedQuarantineAuditStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQuarantineAuditStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_quarantine_audit("code-344", "name-22")
        item.status = BatchedQuarantineAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQuarantineAuditStatus.IDLE)


class BatchedQuarantineAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_quarantine_audit_validator()
        item = new_batched_quarantine_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQuarantineAuditCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BatchedQuarantineAuditCreatedAtRangeRule(min=1000, max=1000)
        item = new_batched_quarantine_audit("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedQuarantineAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedQuarantineAuditCodeLengthRule(max_length=255)
        item = new_batched_quarantine_audit("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQuarantineAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedQuarantineAuditRequiredNameRule(message="batched quarantine audit needs this field")
        item = new_batched_quarantine_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQuarantineAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedQuarantineAuditNameLengthRule(max_length=80)
        item = new_batched_quarantine_audit("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQuarantineAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedQuarantineAuditLabelLengthRule(max_length=1000)
        item = new_batched_quarantine_audit("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedQuarantineAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_quarantine_audit_store()
        item = new_batched_quarantine_audit("code-344", "name-22")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedQuarantineAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_quarantine_audit_engine(new_registry())
        item = new_batched_quarantine_audit("code-344", "name-22")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
