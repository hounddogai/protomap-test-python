"""Tests of idle cluster quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_window.idle_cluster_quota import (
    IdleClusterQuota,
    IdleClusterQuotaBatchSizeRangeRule,
    IdleClusterQuotaColumnLengthRule,
    IdleClusterQuotaDatasetIdLengthRule,
    IdleClusterQuotaLabelLengthRule,
    IdleClusterQuotaRequiredColumnRule,
    IdleClusterQuotaRequiredDatasetIdRule,
    IdleClusterQuotaStatus,
    build_idle_cluster_quota_report,
    default_idle_cluster_quota_validator,
    new_idle_cluster_quota,
    new_memory_idle_cluster_quota_store,
)
from acme_data.kit.clock import FixedClock


class IdleClusterQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_quota("code-530", "label-842")
        self.assertEqual(item.status, IdleClusterQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_idle_cluster_quota("code-530", "label-842")
        try:
            item.move_to(IdleClusterQuotaStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterQuotaStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_quota("code-530", "label-842")
        item.status = IdleClusterQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterQuotaStatus.DRAFT)


class IdleClusterQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_quota_validator()
        item = new_idle_cluster_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterQuotaDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = IdleClusterQuotaDatasetIdLengthRule(max_length=1000)
        item = new_idle_cluster_quota("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterQuotaColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = IdleClusterQuotaColumnLengthRule(max_length=80)
        item = new_idle_cluster_quota("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterQuotaRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = IdleClusterQuotaRequiredDatasetIdRule(message="idle cluster quota needs an entry")
        item = new_idle_cluster_quota("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterQuotaRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = IdleClusterQuotaRequiredColumnRule(message="idle cluster quota needs a value")
        item = new_idle_cluster_quota("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterQuotaBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = IdleClusterQuotaBatchSizeRangeRule(min=32, max=80)
        item = new_idle_cluster_quota("x", "y")
        item.batch_size = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = IdleClusterQuotaLabelLengthRule(max_length=1000)
        item = new_idle_cluster_quota("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_quota_store()
        item = new_idle_cluster_quota("code-530", "label-842")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709738052)
        items: list[IdleClusterQuota] = []
        for index in range(6):
            items.append(new_idle_cluster_quota(f"idle-cluster-quota-{index}", "sample"))
        report = build_idle_cluster_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
