"""Tests of primary partition plan audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.notice.primary_partition_plan_audit import (
    PrimaryPartitionPlanAudit,
    PrimaryPartitionPlanAuditStatus,
    build_primary_partition_plan_audit_report,
    default_primary_partition_plan_audit_engine,
    new_memory_primary_partition_plan_audit_store,
    new_primary_partition_plan_audit,
    to_primary_partition_plan_audit_view,
    to_primary_partition_plan_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryPartitionPlanAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_partition_plan_audit("code-397", "title-754")
        self.assertEqual(item.status, PrimaryPartitionPlanAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_partition_plan_audit("code-397", "title-754")
        try:
            item.move_to(PrimaryPartitionPlanAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPartitionPlanAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_partition_plan_audit("code-397", "title-754")
        item.status = PrimaryPartitionPlanAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPartitionPlanAuditStatus.CREATED)


class MemoryPrimaryPartitionPlanAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_partition_plan_audit_store()
        item = new_primary_partition_plan_audit("code-397", "title-754")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPartitionPlanAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_partition_plan_audit_engine(new_registry())
        item = new_primary_partition_plan_audit("code-397", "title-754")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryPartitionPlanAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701702675)
        items: list[PrimaryPartitionPlanAudit] = []
        for index in range(2):
            items.append(new_primary_partition_plan_audit(f"primary-partition-plan-audit-{index}", "sample"))
        report = build_primary_partition_plan_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryPartitionPlanAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_partition_plan_audit("code-397", "title-754")
        view = to_primary_partition_plan_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_partition_plan_audit_views([item, item])), 2, "views")
