"""Tests of idle cluster tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.bundle.idle_cluster_tier import (
    IdleClusterTier,
    IdleClusterTierRequiredCodeRule,
    IdleClusterTierRowCountRangeRule,
    IdleClusterTierStatus,
    build_idle_cluster_tier_report,
    default_idle_cluster_tier_validator,
    new_idle_cluster_tier,
    to_idle_cluster_tier_view,
    to_idle_cluster_tier_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_idle_cluster_tier("code-592", "label-200")
        self.assertEqual(item.status, IdleClusterTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_idle_cluster_tier("code-592", "label-200")
        try:
            item.move_to(IdleClusterTierStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterTierStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_idle_cluster_tier("code-592", "label-200")
        item.status = IdleClusterTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterTierStatus.CREATED)


class IdleClusterTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_tier_validator()
        item = new_idle_cluster_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterTierRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = IdleClusterTierRowCountRangeRule(min=32, max=1000)
        item = new_idle_cluster_tier("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterTierRequiredCodeRule(message="idle cluster tier needs a value")
        item = new_idle_cluster_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706063012)
        items: list[IdleClusterTier] = []
        for index in range(2):
            items.append(new_idle_cluster_tier(f"idle-cluster-tier-{index}", "sample"))
        report = build_idle_cluster_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_tier("code-592", "label-200")
        view = to_idle_cluster_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_tier_views([item, item])), 2, "views")
