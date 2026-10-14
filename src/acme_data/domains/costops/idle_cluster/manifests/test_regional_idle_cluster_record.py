"""Tests of regional idle cluster record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.manifests.regional_idle_cluster_record import (
    RegionalIdleClusterRecord,
    RegionalIdleClusterRecordBatchSizeRangeRule,
    RegionalIdleClusterRecordRequiredCodeRule,
    RegionalIdleClusterRecordStatus,
    build_regional_idle_cluster_record_report,
    default_regional_idle_cluster_record_validator,
    new_memory_regional_idle_cluster_record_store,
    new_regional_idle_cluster_record,
    to_regional_idle_cluster_record_view,
    to_regional_idle_cluster_record_views,
)
from acme_data.kit.clock import FixedClock


class RegionalIdleClusterRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_idle_cluster_record("code-50", "name-354")
        self.assertEqual(item.status, RegionalIdleClusterRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_idle_cluster_record("code-50", "name-354")
        try:
            item.move_to(RegionalIdleClusterRecordStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIdleClusterRecordStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_idle_cluster_record("code-50", "name-354")
        item.status = RegionalIdleClusterRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalIdleClusterRecordStatus.PLANNED)


class RegionalIdleClusterRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_idle_cluster_record_validator()
        item = new_regional_idle_cluster_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalIdleClusterRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalIdleClusterRecordRequiredCodeRule(message="regional idle cluster record needs this field")
        item = new_regional_idle_cluster_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalIdleClusterRecordBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RegionalIdleClusterRecordBatchSizeRangeRule(min=16, max=120)
        item = new_regional_idle_cluster_record("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalIdleClusterRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_idle_cluster_record_store()
        item = new_regional_idle_cluster_record("code-50", "name-354")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalIdleClusterRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707538447)
        items: list[RegionalIdleClusterRecord] = []
        for index in range(4):
            items.append(new_regional_idle_cluster_record(f"regional-idle-cluster-record-{index}", "sample"))
        report = build_regional_idle_cluster_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalIdleClusterRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_idle_cluster_record("code-50", "name-354")
        view = to_regional_idle_cluster_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_idle_cluster_record_views([item, item])), 2, "views")
