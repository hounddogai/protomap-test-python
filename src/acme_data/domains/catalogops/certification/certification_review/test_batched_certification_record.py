"""Tests of batched certification record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_review.batched_certification_record import (
    BatchedCertificationRecordStatus,
    new_batched_certification_record,
    new_memory_batched_certification_record_store,
    to_batched_certification_record_view,
    to_batched_certification_record_views,
)


class BatchedCertificationRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_certification_record("code-865", "label-17")
        self.assertEqual(item.status, BatchedCertificationRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_certification_record("code-865", "label-17")
        try:
            item.move_to(BatchedCertificationRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCertificationRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_certification_record("code-865", "label-17")
        item.status = BatchedCertificationRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCertificationRecordStatus.PLANNED)


class MemoryBatchedCertificationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_certification_record_store()
        item = new_batched_certification_record("code-865", "label-17")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCertificationRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_certification_record("code-865", "label-17")
        view = to_batched_certification_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_certification_record_views([item, item])), 2, "views")
