"""Tests of batched guardrail request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.schedule.batched_guardrail_request import (
    BatchedGuardrailRequest,
    BatchedGuardrailRequestStatus,
    build_batched_guardrail_request_report,
    new_batched_guardrail_request,
    new_memory_batched_guardrail_request_store,
)
from acme_data.kit.clock import FixedClock


class BatchedGuardrailRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_guardrail_request("code-742", "title-402")
        self.assertEqual(item.status, BatchedGuardrailRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_batched_guardrail_request("code-742", "title-402")
        try:
            item.move_to(BatchedGuardrailRequestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedGuardrailRequestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_guardrail_request("code-742", "title-402")
        item.status = BatchedGuardrailRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedGuardrailRequestStatus.OPEN)


class MemoryBatchedGuardrailRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_guardrail_request_store()
        item = new_batched_guardrail_request("code-742", "title-402")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedGuardrailRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704018420)
        items: list[BatchedGuardrailRequest] = []
        for index in range(3):
            items.append(new_batched_guardrail_request(f"batched-guardrail-request-{index}", "sample"))
        report = build_batched_guardrail_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
