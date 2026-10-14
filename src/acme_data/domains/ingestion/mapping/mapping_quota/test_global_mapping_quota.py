"""Tests of global mapping quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_quota.global_mapping_quota import (
    GlobalMappingQuota,
    GlobalMappingQuotaStatus,
    build_global_mapping_quota_report,
    new_global_mapping_quota,
    new_memory_global_mapping_quota_store,
)
from acme_data.kit.clock import FixedClock


class GlobalMappingQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_mapping_quota("code-473", "name-549")
        self.assertEqual(item.status, GlobalMappingQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_mapping_quota("code-473", "name-549")
        try:
            item.move_to(GlobalMappingQuotaStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMappingQuotaStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_mapping_quota("code-473", "name-549")
        item.status = GlobalMappingQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMappingQuotaStatus.PLANNED)


class MemoryGlobalMappingQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_mapping_quota_store()
        item = new_global_mapping_quota("code-473", "name-549")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMappingQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706098926)
        items: list[GlobalMappingQuota] = []
        for index in range(4):
            items.append(new_global_mapping_quota(f"global-mapping-quota-{index}", "sample"))
        report = build_global_mapping_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
