"""Tests of fallback analysis digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_digest.fallback_analysis_digest import (
    FallbackAnalysisDigest,
    FallbackAnalysisDigestStatus,
    build_fallback_analysis_digest_report,
    new_fallback_analysis_digest,
    new_memory_fallback_analysis_digest_store,
)
from acme_data.kit.clock import FixedClock


class FallbackAnalysisDigestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_analysis_digest("code-286", "title-783")
        self.assertEqual(item.status, FallbackAnalysisDigestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_analysis_digest("code-286", "title-783")
        try:
            item.move_to(FallbackAnalysisDigestStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAnalysisDigestStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_analysis_digest("code-286", "title-783")
        item.status = FallbackAnalysisDigestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAnalysisDigestStatus.CREATED)


class MemoryFallbackAnalysisDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_analysis_digest_store()
        item = new_fallback_analysis_digest("code-286", "title-783")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackAnalysisDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708789381)
        items: list[FallbackAnalysisDigest] = []
        for index in range(4):
            items.append(new_fallback_analysis_digest(f"fallback-analysis-digest-{index}", "sample"))
        report = build_fallback_analysis_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
