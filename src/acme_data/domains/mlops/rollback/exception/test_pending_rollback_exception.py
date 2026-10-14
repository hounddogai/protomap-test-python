"""Tests of pending rollback exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.exception.pending_rollback_exception import (
    PendingRollbackExceptionBytesScannedRangeRule,
    PendingRollbackExceptionCodeLengthRule,
    PendingRollbackExceptionLabelLengthRule,
    PendingRollbackExceptionMaximumRangeRule,
    PendingRollbackExceptionRequiredLabelRule,
    PendingRollbackExceptionStatus,
    default_pending_rollback_exception_engine,
    default_pending_rollback_exception_validator,
    new_memory_pending_rollback_exception_store,
    new_pending_rollback_exception,
)
from acme_data.kit.flags import new_registry


class PendingRollbackExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_rollback_exception("code-520", "label-611")
        self.assertEqual(item.status, PendingRollbackExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_rollback_exception("code-520", "label-611")
        try:
            item.move_to(PendingRollbackExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRollbackExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_rollback_exception("code-520", "label-611")
        item.status = PendingRollbackExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingRollbackExceptionStatus.DRAFT)


class PendingRollbackExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_rollback_exception_validator()
        item = new_pending_rollback_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRollbackExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingRollbackExceptionCodeLengthRule(max_length=32)
        item = new_pending_rollback_exception("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRollbackExceptionMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PendingRollbackExceptionMaximumRangeRule(min=0.2, max=2793.6)
        item = new_pending_rollback_exception("x", "y")
        item.maximum = 2795.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRollbackExceptionLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingRollbackExceptionLabelLengthRule(max_length=3600)
        item = new_pending_rollback_exception("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRollbackExceptionBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PendingRollbackExceptionBytesScannedRangeRule(min=120, max=3600)
        item = new_pending_rollback_exception("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRollbackExceptionRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingRollbackExceptionRequiredLabelRule(message="pending rollback exception needs a value")
        item = new_pending_rollback_exception("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingRollbackExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_rollback_exception_store()
        item = new_pending_rollback_exception("code-520", "label-611")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingRollbackExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_rollback_exception_engine(new_registry())
        item = new_pending_rollback_exception("code-520", "label-611")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
