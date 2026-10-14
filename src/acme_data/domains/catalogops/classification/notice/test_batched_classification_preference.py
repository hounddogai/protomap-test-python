"""Tests of batched classification preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.notice.batched_classification_preference import (
    BatchedClassificationPreference,
    BatchedClassificationPreferenceStatus,
    build_batched_classification_preference_report,
    new_batched_classification_preference,
    new_memory_batched_classification_preference_store,
    to_batched_classification_preference_view,
    to_batched_classification_preference_views,
)
from acme_data.kit.clock import FixedClock


class BatchedClassificationPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_classification_preference("code-292", "title-549")
        self.assertEqual(item.status, BatchedClassificationPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_classification_preference("code-292", "title-549")
        try:
            item.move_to(BatchedClassificationPreferenceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedClassificationPreferenceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_classification_preference("code-292", "title-549")
        item.status = BatchedClassificationPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedClassificationPreferenceStatus.DRAFT)


class MemoryBatchedClassificationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_classification_preference_store()
        item = new_batched_classification_preference("code-292", "title-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedClassificationPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704415770)
        items: list[BatchedClassificationPreference] = []
        for index in range(5):
            items.append(new_batched_classification_preference(
                f"batched-classification-preference-{index}",
                "sample",
            ))
        report = build_batched_classification_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedClassificationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_classification_preference("code-292", "title-549")
        view = to_batched_classification_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_classification_preference_views([item, item])), 2, "views")
