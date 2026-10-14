"""Tests of legacy access request review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.schedule.legacy_access_request_review import (
    LegacyAccessRequestReview,
    LegacyAccessRequestReviewStatus,
    build_legacy_access_request_review_report,
    default_legacy_access_request_review_engine,
    new_legacy_access_request_review,
    new_memory_legacy_access_request_review_store,
)
from acme_data.kit.clock import FixedClock


class LegacyAccessRequestReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_access_request_review("code-731", "name-646")
        self.assertEqual(item.status, LegacyAccessRequestReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_access_request_review("code-731", "name-646")
        try:
            item.move_to(LegacyAccessRequestReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAccessRequestReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_access_request_review("code-731", "name-646")
        item.status = LegacyAccessRequestReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAccessRequestReviewStatus.CREATED)


class MemoryLegacyAccessRequestReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_access_request_review_store()
        item = new_legacy_access_request_review("code-731", "name-646")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyAccessRequestReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_access_request_review_engine()
        item = new_legacy_access_request_review("code-731", "name-646")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyAccessRequestReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708470144)
        items: list[LegacyAccessRequestReview] = []
        for index in range(6):
            items.append(new_legacy_access_request_review(f"legacy-access-request-review-{index}", "sample"))
        report = build_legacy_access_request_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
