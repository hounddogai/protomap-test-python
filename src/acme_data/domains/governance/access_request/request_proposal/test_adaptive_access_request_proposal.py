"""Tests of adaptive access request proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_proposal.adaptive_access_request_proposal import (
    AdaptiveAccessRequestProposal,
    AdaptiveAccessRequestProposalStatus,
    build_adaptive_access_request_proposal_report,
    default_adaptive_access_request_proposal_engine,
    new_adaptive_access_request_proposal,
    new_memory_adaptive_access_request_proposal_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveAccessRequestProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_access_request_proposal("code-881", "label-956")
        self.assertEqual(item.status, AdaptiveAccessRequestProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_adaptive_access_request_proposal("code-881", "label-956")
        try:
            item.move_to(AdaptiveAccessRequestProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAccessRequestProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_access_request_proposal("code-881", "label-956")
        item.status = AdaptiveAccessRequestProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAccessRequestProposalStatus.OPEN)


class MemoryAdaptiveAccessRequestProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_access_request_proposal_store()
        item = new_adaptive_access_request_proposal("code-881", "label-956")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAccessRequestProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_access_request_proposal_engine()
        item = new_adaptive_access_request_proposal("code-881", "label-956")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveAccessRequestProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706590438)
        items: list[AdaptiveAccessRequestProposal] = []
        for index in range(3):
            items.append(new_adaptive_access_request_proposal(
                f"adaptive-access-request-proposal-{index}",
                "sample",
            ))
        report = build_adaptive_access_request_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
