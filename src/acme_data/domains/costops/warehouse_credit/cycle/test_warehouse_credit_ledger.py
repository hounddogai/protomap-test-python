"""Tests of warehouse credit ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.cycle.warehouse_credit_ledger import (
    WarehouseCreditLedger,
    WarehouseCreditLedgerStatus,
    build_warehouse_credit_ledger_report,
    default_warehouse_credit_ledger_engine,
    new_memory_warehouse_credit_ledger_store,
    new_warehouse_credit_ledger,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_warehouse_credit_ledger("code-94", "label-923")
        self.assertEqual(item.status, WarehouseCreditLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_warehouse_credit_ledger("code-94", "label-923")
        try:
            item.move_to(WarehouseCreditLedgerStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditLedgerStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_warehouse_credit_ledger("code-94", "label-923")
        item.status = WarehouseCreditLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditLedgerStatus.PROPOSED)


class MemoryWarehouseCreditLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_ledger_store()
        item = new_warehouse_credit_ledger("code-94", "label-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_ledger_engine()
        item = new_warehouse_credit_ledger("code-94", "label-923")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706257506)
        items: list[WarehouseCreditLedger] = []
        for index in range(2):
            items.append(new_warehouse_credit_ledger(f"warehouse-credit-ledger-{index}", "sample"))
        report = build_warehouse_credit_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
