"""Tests of certification plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.schedule.certification_plan import (
    CertificationPlan,
    CertificationPlanStatus,
    build_certification_plan_report,
    new_certification_plan,
    new_memory_certification_plan_store,
)
from acme_data.kit.clock import FixedClock


class CertificationPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_certification_plan("code-264", "label-649")
        self.assertEqual(item.status, CertificationPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_certification_plan("code-264", "label-649")
        try:
            item.move_to(CertificationPlanStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationPlanStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_certification_plan("code-264", "label-649")
        item.status = CertificationPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CertificationPlanStatus.PLANNED)


class MemoryCertificationPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_plan_store()
        item = new_certification_plan("code-264", "label-649")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700104701)
        items: list[CertificationPlan] = []
        for index in range(3):
            items.append(new_certification_plan(f"certification-plan-{index}", "sample"))
        report = build_certification_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
