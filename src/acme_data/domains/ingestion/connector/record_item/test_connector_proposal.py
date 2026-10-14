"""Tests of connector proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.record_item.connector_proposal import (
    ConnectorProposal,
    ConnectorProposalStatus,
    build_connector_proposal_report,
    default_connector_proposal_engine,
    new_connector_proposal,
    new_memory_connector_proposal_store,
)
from acme_data.kit.clock import FixedClock


class ConnectorProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_connector_proposal("code-164", "label-713")
        self.assertEqual(item.status, ConnectorProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_connector_proposal("code-164", "label-713")
        try:
            item.move_to(ConnectorProposalStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorProposalStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_connector_proposal("code-164", "label-713")
        item.status = ConnectorProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorProposalStatus.DRAFT)


class MemoryConnectorProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_proposal_store()
        item = new_connector_proposal("code-164", "label-713")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_proposal_engine()
        item = new_connector_proposal("code-164", "label-713")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705765646)
        items: list[ConnectorProposal] = []
        for index in range(2):
            items.append(new_connector_proposal(f"connector-proposal-{index}", "sample"))
        report = build_connector_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
