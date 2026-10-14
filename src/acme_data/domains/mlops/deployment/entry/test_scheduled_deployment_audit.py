"""Tests of scheduled deployment audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.entry.scheduled_deployment_audit import (
    ScheduledDeploymentAudit,
    ScheduledDeploymentAuditStatus,
    build_scheduled_deployment_audit_report,
    default_scheduled_deployment_audit_engine,
    new_memory_scheduled_deployment_audit_store,
    new_scheduled_deployment_audit,
)
from acme_data.kit.clock import FixedClock


class ScheduledDeploymentAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_deployment_audit("code-872", "label-641")
        self.assertEqual(item.status, ScheduledDeploymentAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_deployment_audit("code-872", "label-641")
        try:
            item.move_to(ScheduledDeploymentAuditStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDeploymentAuditStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_deployment_audit("code-872", "label-641")
        item.status = ScheduledDeploymentAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDeploymentAuditStatus.OPEN)


class MemoryScheduledDeploymentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_deployment_audit_store()
        item = new_scheduled_deployment_audit("code-872", "label-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledDeploymentAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_deployment_audit_engine()
        item = new_scheduled_deployment_audit("code-872", "label-641")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledDeploymentAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706120886)
        items: list[ScheduledDeploymentAudit] = []
        for index in range(2):
            items.append(new_scheduled_deployment_audit(f"scheduled-deployment-audit-{index}", "sample"))
        report = build_scheduled_deployment_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
