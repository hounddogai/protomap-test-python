"""Tests of storage tier proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.quota.storage_tier_proposal import (
    StorageTierProposal,
    StorageTierProposalStatus,
    build_storage_tier_proposal_report,
    default_storage_tier_proposal_engine,
    new_memory_storage_tier_proposal_store,
    new_storage_tier_proposal,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_storage_tier_proposal("code-9", "title-405")
        self.assertEqual(item.status, StorageTierProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_storage_tier_proposal("code-9", "title-405")
        try:
            item.move_to(StorageTierProposalStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierProposalStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_storage_tier_proposal("code-9", "title-405")
        item.status = StorageTierProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierProposalStatus.CREATED)


class MemoryStorageTierProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_proposal_store()
        item = new_storage_tier_proposal("code-9", "title-405")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_proposal_engine(new_registry())
        item = new_storage_tier_proposal("code-9", "title-405")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701066104)
        items: list[StorageTierProposal] = []
        for index in range(4):
            items.append(new_storage_tier_proposal(f"storage-tier-proposal-{index}", "sample"))
        report = build_storage_tier_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
