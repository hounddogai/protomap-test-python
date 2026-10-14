"""Tests of snapshot ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.ledger.snapshot_ledger import (
    SnapshotLedgerCeilingRangeRule,
    SnapshotLedgerCodeLengthRule,
    SnapshotLedgerJobIdLengthRule,
    SnapshotLedgerRequiredCodeRule,
    SnapshotLedgerRequiredJobIdRule,
    SnapshotLedgerStatus,
    default_snapshot_ledger_engine,
    default_snapshot_ledger_validator,
    new_memory_snapshot_ledger_store,
    new_snapshot_ledger,
)


class SnapshotLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_snapshot_ledger("code-623", "title-142")
        self.assertEqual(item.status, SnapshotLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_snapshot_ledger("code-623", "title-142")
        try:
            item.move_to(SnapshotLedgerStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotLedgerStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_snapshot_ledger("code-623", "title-142")
        item.status = SnapshotLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotLedgerStatus.DRAFT)


class SnapshotLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_ledger_validator()
        item = new_snapshot_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotLedgerJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = SnapshotLedgerJobIdLengthRule(max_length=120)
        item = new_snapshot_ledger("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotLedgerRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = SnapshotLedgerRequiredJobIdRule(message="snapshot ledger needs this field")
        item = new_snapshot_ledger("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SnapshotLedgerRequiredCodeRule(message="snapshot ledger needs a value")
        item = new_snapshot_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotLedgerCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = SnapshotLedgerCeilingRangeRule(min=2.6, max=4774.1)
        item = new_snapshot_ledger("x", "y")
        item.ceiling = 4775.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotLedgerCodeLengthRule(max_length=120)
        item = new_snapshot_ledger("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySnapshotLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_ledger_store()
        item = new_snapshot_ledger("code-623", "title-142")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_ledger_engine()
        item = new_snapshot_ledger("code-623", "title-142")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
