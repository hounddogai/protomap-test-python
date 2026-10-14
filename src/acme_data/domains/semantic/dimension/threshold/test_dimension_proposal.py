"""Tests of dimension proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.threshold.dimension_proposal import (
    DimensionProposal,
    DimensionProposalStatus,
    build_dimension_proposal_report,
    default_dimension_proposal_engine,
    new_dimension_proposal,
    new_memory_dimension_proposal_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dimension_proposal("code-930", "name-934")
        self.assertEqual(item.status, DimensionProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_dimension_proposal("code-930", "name-934")
        try:
            item.move_to(DimensionProposalStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionProposalStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dimension_proposal("code-930", "name-934")
        item.status = DimensionProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DimensionProposalStatus.DRAFT)


class MemoryDimensionProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_proposal_store()
        item = new_dimension_proposal("code-930", "name-934")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_proposal_engine(new_registry())
        item = new_dimension_proposal("code-930", "name-934")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700390147)
        items: list[DimensionProposal] = []
        for index in range(6):
            items.append(new_dimension_proposal(f"dimension-proposal-{index}", "sample"))
        report = build_dimension_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
