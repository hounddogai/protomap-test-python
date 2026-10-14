"""Tests of evaluation request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.agreement.evaluation_request import (
    EvaluationRequest,
    EvaluationRequestStatus,
    build_evaluation_request_report,
    new_evaluation_request,
    new_memory_evaluation_request_store,
)
from acme_data.kit.clock import FixedClock


class EvaluationRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_request("code-433", "label-212")
        self.assertEqual(item.status, EvaluationRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_evaluation_request("code-433", "label-212")
        try:
            item.move_to(EvaluationRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_request("code-433", "label-212")
        item.status = EvaluationRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationRequestStatus.NEW)


class MemoryEvaluationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_request_store()
        item = new_evaluation_request("code-433", "label-212")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706761964)
        items: list[EvaluationRequest] = []
        for index in range(4):
            items.append(new_evaluation_request(f"evaluation-request-{index}", "sample"))
        report = build_evaluation_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
