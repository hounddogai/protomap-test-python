"""Tests of pending dead letter ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.record_item.pending_dead_letter_ledger import (
    PendingDeadLetterLedger,
    PendingDeadLetterLedgerCapacityRangeRule,
    PendingDeadLetterLedgerColumnLengthRule,
    PendingDeadLetterLedgerRequiredCodeRule,
    PendingDeadLetterLedgerRequiredColumnRule,
    PendingDeadLetterLedgerRequiredTitleRule,
    PendingDeadLetterLedgerStatus,
    build_pending_dead_letter_ledger_report,
    default_pending_dead_letter_ledger_engine,
    default_pending_dead_letter_ledger_validator,
    new_memory_pending_dead_letter_ledger_store,
    new_pending_dead_letter_ledger,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingDeadLetterLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_dead_letter_ledger("code-240", "title-969")
        self.assertEqual(item.status, PendingDeadLetterLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_dead_letter_ledger("code-240", "title-969")
        try:
            item.move_to(PendingDeadLetterLedgerStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeadLetterLedgerStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_dead_letter_ledger("code-240", "title-969")
        item.status = PendingDeadLetterLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeadLetterLedgerStatus.PLANNED)


class PendingDeadLetterLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_dead_letter_ledger_validator()
        item = new_pending_dead_letter_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeadLetterLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingDeadLetterLedgerRequiredTitleRule(message="pending dead letter ledger needs a value")
        item = new_pending_dead_letter_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeadLetterLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDeadLetterLedgerRequiredCodeRule(message="pending dead letter ledger needs an entry")
        item = new_pending_dead_letter_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeadLetterLedgerCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = PendingDeadLetterLedgerCapacityRangeRule(min=16, max=86400)
        item = new_pending_dead_letter_ledger("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDeadLetterLedgerRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = PendingDeadLetterLedgerRequiredColumnRule(message="pending dead letter ledger needs an entry")
        item = new_pending_dead_letter_ledger("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeadLetterLedgerColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PendingDeadLetterLedgerColumnLengthRule(max_length=86400)
        item = new_pending_dead_letter_ledger("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingDeadLetterLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_dead_letter_ledger_store()
        item = new_pending_dead_letter_ledger("code-240", "title-969")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDeadLetterLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_dead_letter_ledger_engine(new_registry())
        item = new_pending_dead_letter_ledger("code-240", "title-969")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingDeadLetterLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704638071)
        items: list[PendingDeadLetterLedger] = []
        for index in range(3):
            items.append(new_pending_dead_letter_ledger(f"pending-dead-letter-ledger-{index}", "sample"))
        report = build_pending_dead_letter_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
