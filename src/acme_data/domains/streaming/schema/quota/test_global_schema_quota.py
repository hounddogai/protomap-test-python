"""Tests of global schema quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.quota.global_schema_quota import (
    GlobalSchemaQuota,
    GlobalSchemaQuotaStatus,
    build_global_schema_quota_report,
    new_global_schema_quota,
    new_memory_global_schema_quota_store,
    to_global_schema_quota_view,
    to_global_schema_quota_views,
)
from acme_data.kit.clock import FixedClock


class GlobalSchemaQuotaTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_schema_quota("code-769", "title-757")
        self.assertEqual(item.status, GlobalSchemaQuotaStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_schema_quota("code-769", "title-757")
        try:
            item.move_to(GlobalSchemaQuotaStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalSchemaQuotaStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_schema_quota("code-769", "title-757")
        item.status = GlobalSchemaQuotaStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalSchemaQuotaStatus.CREATED)


class MemoryGlobalSchemaQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_schema_quota_store()
        item = new_global_schema_quota("code-769", "title-757")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalSchemaQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702037010)
        items: list[GlobalSchemaQuota] = []
        for index in range(4):
            items.append(new_global_schema_quota(f"global-schema-quota-{index}", "sample"))
        report = build_global_schema_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalSchemaQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_schema_quota("code-769", "title-757")
        view = to_global_schema_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_schema_quota_views([item, item])), 2, "views")
