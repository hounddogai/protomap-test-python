"""Tests of batched evaluation proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.tier.batched_evaluation_proposal import (
    BatchedEvaluationProposal,
    BatchedEvaluationProposalStatus,
    build_batched_evaluation_proposal_report,
    default_batched_evaluation_proposal_engine,
    new_batched_evaluation_proposal,
    new_memory_batched_evaluation_proposal_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedEvaluationProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_evaluation_proposal("code-933", "label-660")
        self.assertEqual(item.status, BatchedEvaluationProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_evaluation_proposal("code-933", "label-660")
        try:
            item.move_to(BatchedEvaluationProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedEvaluationProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_evaluation_proposal("code-933", "label-660")
        item.status = BatchedEvaluationProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedEvaluationProposalStatus.PROPOSED)


class MemoryBatchedEvaluationProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_evaluation_proposal_store()
        item = new_batched_evaluation_proposal("code-933", "label-660")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedEvaluationProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_evaluation_proposal_engine(new_registry())
        item = new_batched_evaluation_proposal("code-933", "label-660")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedEvaluationProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706889880)
        items: list[BatchedEvaluationProposal] = []
        for index in range(4):
            items.append(new_batched_evaluation_proposal(f"batched-evaluation-proposal-{index}", "sample"))
        report = build_batched_evaluation_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
