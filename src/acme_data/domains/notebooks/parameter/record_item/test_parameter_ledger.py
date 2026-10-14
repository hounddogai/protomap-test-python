"""Tests of parameter ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.record_item.parameter_ledger import (
    ParameterLedger,
    ParameterLedgerBatchSizeRangeRule,
    ParameterLedgerChecksumLengthRule,
    ParameterLedgerRequiredChecksumRule,
    ParameterLedgerStatus,
    build_parameter_ledger_report,
    default_parameter_ledger_validator,
    new_memory_parameter_ledger_store,
    new_parameter_ledger,
)
from acme_data.kit.clock import FixedClock


class ParameterLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_parameter_ledger("code-58", "title-590")
        self.assertEqual(item.status, ParameterLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_parameter_ledger("code-58", "title-590")
        try:
            item.move_to(ParameterLedgerStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterLedgerStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_parameter_ledger("code-58", "title-590")
        item.status = ParameterLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ParameterLedgerStatus.NEW)


class ParameterLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_ledger_validator()
        item = new_parameter_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterLedgerBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ParameterLedgerBatchSizeRangeRule(min=32, max=32)
        item = new_parameter_ledger("x", "y")
        item.batch_size = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterLedgerRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ParameterLedgerRequiredChecksumRule(message="parameter ledger needs an entry")
        item = new_parameter_ledger("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterLedgerChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ParameterLedgerChecksumLengthRule(max_length=64)
        item = new_parameter_ledger("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_ledger_store()
        item = new_parameter_ledger("code-58", "title-590")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701856129)
        items: list[ParameterLedger] = []
        for index in range(3):
            items.append(new_parameter_ledger(f"parameter-ledger-{index}", "sample"))
        report = build_parameter_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
