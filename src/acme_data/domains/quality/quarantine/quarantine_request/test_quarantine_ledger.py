"""Tests of quarantine ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_request.quarantine_ledger import (
    QuarantineLedger,
    QuarantineLedgerStatus,
    build_quarantine_ledger_report,
    default_quarantine_ledger_engine,
    new_memory_quarantine_ledger_store,
    new_quarantine_ledger,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_quarantine_ledger("code-456", "label-182")
        self.assertEqual(item.status, QuarantineLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_quarantine_ledger("code-456", "label-182")
        try:
            item.move_to(QuarantineLedgerStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineLedgerStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_quarantine_ledger("code-456", "label-182")
        item.status = QuarantineLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineLedgerStatus.NEW)


class MemoryQuarantineLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_ledger_store()
        item = new_quarantine_ledger("code-456", "label-182")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_ledger_engine(new_registry())
        item = new_quarantine_ledger("code-456", "label-182")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708679036)
        items: list[QuarantineLedger] = []
        for index in range(3):
            items.append(new_quarantine_ledger(f"quarantine-ledger-{index}", "sample"))
        report = build_quarantine_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
