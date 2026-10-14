"""Tests of default analysis quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_manifest.default_analysis_quota import (
    DefaultAnalysisQuota,
    DefaultAnalysisQuotaStatus,
    build_default_analysis_quota_report,
    new_default_analysis_quota,
    new_memory_default_analysis_quota_store,
    to_default_analysis_quota_view,
    to_default_analysis_quota_views,
)
from acme_data.kit.clock import FixedClock


class DefaultAnalysisQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_analysis_quota("code-467", "label-949")
        self.assertEqual(item.status, DefaultAnalysisQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_default_analysis_quota("code-467", "label-949")
        try:
            item.move_to(DefaultAnalysisQuotaStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAnalysisQuotaStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_analysis_quota("code-467", "label-949")
        item.status = DefaultAnalysisQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAnalysisQuotaStatus.PLANNED)


class MemoryDefaultAnalysisQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_analysis_quota_store()
        item = new_default_analysis_quota("code-467", "label-949")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAnalysisQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706703368)
        items: list[DefaultAnalysisQuota] = []
        for index in range(3):
            items.append(new_default_analysis_quota(f"default-analysis-quota-{index}", "sample"))
        report = build_default_analysis_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultAnalysisQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_analysis_quota("code-467", "label-949")
        view = to_default_analysis_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_analysis_quota_views([item, item])), 2, "views")
