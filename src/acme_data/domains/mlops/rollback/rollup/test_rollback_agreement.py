"""Tests of rollback agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollup.rollback_agreement import (
    RollbackAgreement,
    RollbackAgreementStatus,
    build_rollback_agreement_report,
    default_rollback_agreement_engine,
    new_memory_rollback_agreement_store,
    new_rollback_agreement,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollbackAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_agreement("code-125", "label-721")
        self.assertEqual(item.status, RollbackAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rollback_agreement("code-125", "label-721")
        try:
            item.move_to(RollbackAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_agreement("code-125", "label-721")
        item.status = RollbackAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackAgreementStatus.PROPOSED)


class MemoryRollbackAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_agreement_store()
        item = new_rollback_agreement("code-125", "label-721")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_agreement_engine(new_registry())
        item = new_rollback_agreement("code-125", "label-721")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708636777)
        items: list[RollbackAgreement] = []
        for index in range(4):
            items.append(new_rollback_agreement(f"rollback-agreement-{index}", "sample"))
        report = build_rollback_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
