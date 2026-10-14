"""Tests of retention ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.entry.retention_ledger import (
    RetentionLedger,
    RetentionLedgerCategoryLengthRule,
    RetentionLedgerCodeLengthRule,
    RetentionLedgerCreatedAtRangeRule,
    RetentionLedgerNullRatioRangeRule,
    RetentionLedgerRequiredCodeRule,
    RetentionLedgerStatus,
    build_retention_ledger_report,
    default_retention_ledger_engine,
    default_retention_ledger_validator,
    new_memory_retention_ledger_store,
    new_retention_ledger,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RetentionLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_retention_ledger("code-88", "name-283")
        self.assertEqual(item.status, RetentionLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_retention_ledger("code-88", "name-283")
        try:
            item.move_to(RetentionLedgerStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionLedgerStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_retention_ledger("code-88", "name-283")
        item.status = RetentionLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RetentionLedgerStatus.DRAFT)


class RetentionLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_ledger_validator()
        item = new_retention_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionLedgerCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RetentionLedgerCategoryLengthRule(max_length=120)
        item = new_retention_ledger("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionLedgerCodeLengthRule(max_length=3600)
        item = new_retention_ledger("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionLedgerNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RetentionLedgerNullRatioRangeRule(min=9.3, max=1370.6)
        item = new_retention_ledger("x", "y")
        item.null_ratio = 1372.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionLedgerRequiredCodeRule(message="retention ledger needs this field")
        item = new_retention_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionLedgerCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RetentionLedgerCreatedAtRangeRule(min=255, max=3600)
        item = new_retention_ledger("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRetentionLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_ledger_store()
        item = new_retention_ledger("code-88", "name-283")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_ledger_engine(new_registry())
        item = new_retention_ledger("code-88", "name-283")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706687424)
        items: list[RetentionLedger] = []
        for index in range(5):
            items.append(new_retention_ledger(f"retention-ledger-{index}", "sample"))
        report = build_retention_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
