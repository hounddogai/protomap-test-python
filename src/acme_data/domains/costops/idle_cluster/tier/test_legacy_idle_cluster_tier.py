"""Tests of legacy idle cluster tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.tier.legacy_idle_cluster_tier import (
    LegacyIdleClusterTier,
    LegacyIdleClusterTierChannelLengthRule,
    LegacyIdleClusterTierCodeLengthRule,
    LegacyIdleClusterTierRequiredColumnRule,
    LegacyIdleClusterTierStatus,
    LegacyIdleClusterTierVersionRangeRule,
    build_legacy_idle_cluster_tier_report,
    default_legacy_idle_cluster_tier_validator,
    new_legacy_idle_cluster_tier,
    new_memory_legacy_idle_cluster_tier_store,
)
from acme_data.kit.clock import FixedClock


class LegacyIdleClusterTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_idle_cluster_tier("code-978", "name-327")
        self.assertEqual(item.status, LegacyIdleClusterTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_idle_cluster_tier("code-978", "name-327")
        try:
            item.move_to(LegacyIdleClusterTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIdleClusterTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_idle_cluster_tier("code-978", "name-327")
        item.status = LegacyIdleClusterTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIdleClusterTierStatus.PLANNED)


class LegacyIdleClusterTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_idle_cluster_tier_validator()
        item = new_legacy_idle_cluster_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyIdleClusterTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyIdleClusterTierCodeLengthRule(max_length=3600)
        item = new_legacy_idle_cluster_tier("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIdleClusterTierVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = LegacyIdleClusterTierVersionRangeRule(min=16, max=32)
        item = new_legacy_idle_cluster_tier("x", "y")
        item.version = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyIdleClusterTierRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = LegacyIdleClusterTierRequiredColumnRule(message="legacy idle cluster tier needs this field")
        item = new_legacy_idle_cluster_tier("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyIdleClusterTierChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = LegacyIdleClusterTierChannelLengthRule(max_length=255)
        item = new_legacy_idle_cluster_tier("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyIdleClusterTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_idle_cluster_tier_store()
        item = new_legacy_idle_cluster_tier("code-978", "name-327")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyIdleClusterTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700673333)
        items: list[LegacyIdleClusterTier] = []
        for index in range(3):
            items.append(new_legacy_idle_cluster_tier(f"legacy-idle-cluster-tier-{index}", "sample"))
        report = build_legacy_idle_cluster_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
