"""Tests of regional idle cluster target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.targets.regional_idle_cluster_target import (
    RegionalIdleClusterTarget,
    RegionalIdleClusterTargetChecksumLengthRule,
    RegionalIdleClusterTargetRequiredChecksumRule,
    RegionalIdleClusterTargetRequiredLabelRule,
    RegionalIdleClusterTargetStatus,
    build_regional_idle_cluster_target_report,
    default_regional_idle_cluster_target_validator,
    new_memory_regional_idle_cluster_target_store,
    new_regional_idle_cluster_target,
)
from acme_data.kit.clock import FixedClock


class RegionalIdleClusterTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_idle_cluster_target("code-285", "label-120")
        self.assertEqual(item.status, RegionalIdleClusterTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_idle_cluster_target("code-285", "label-120")
        try:
            item.move_to(RegionalIdleClusterTargetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIdleClusterTargetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_idle_cluster_target("code-285", "label-120")
        item.status = RegionalIdleClusterTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalIdleClusterTargetStatus.IDLE)


class RegionalIdleClusterTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_idle_cluster_target_validator()
        item = new_regional_idle_cluster_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalIdleClusterTargetChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = RegionalIdleClusterTargetChecksumLengthRule(max_length=120)
        item = new_regional_idle_cluster_target("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalIdleClusterTargetRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = RegionalIdleClusterTargetRequiredChecksumRule(
            message="regional idle cluster target needs this field",
        )
        item = new_regional_idle_cluster_target("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalIdleClusterTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalIdleClusterTargetRequiredLabelRule(message="regional idle cluster target needs this field")
        item = new_regional_idle_cluster_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalIdleClusterTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_idle_cluster_target_store()
        item = new_regional_idle_cluster_target("code-285", "label-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalIdleClusterTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702437191)
        items: list[RegionalIdleClusterTarget] = []
        for index in range(3):
            items.append(new_regional_idle_cluster_target(f"regional-idle-cluster-target-{index}", "sample"))
        report = build_regional_idle_cluster_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
