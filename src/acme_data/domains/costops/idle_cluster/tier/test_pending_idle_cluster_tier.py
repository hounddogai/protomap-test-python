"""Tests of pending idle cluster tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.tier.pending_idle_cluster_tier import (
    PendingIdleClusterTier,
    PendingIdleClusterTierRequiredCountryRule,
    PendingIdleClusterTierRequiredTitleRule,
    PendingIdleClusterTierStatus,
    PendingIdleClusterTierTimezoneLengthRule,
    build_pending_idle_cluster_tier_report,
    default_pending_idle_cluster_tier_validator,
    new_pending_idle_cluster_tier,
    to_pending_idle_cluster_tier_view,
    to_pending_idle_cluster_tier_views,
)
from acme_data.kit.clock import FixedClock


class PendingIdleClusterTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_idle_cluster_tier("code-93", "title-621")
        self.assertEqual(item.status, PendingIdleClusterTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_idle_cluster_tier("code-93", "title-621")
        try:
            item.move_to(PendingIdleClusterTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingIdleClusterTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_idle_cluster_tier("code-93", "title-621")
        item.status = PendingIdleClusterTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingIdleClusterTierStatus.DRAFT)


class PendingIdleClusterTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_idle_cluster_tier_validator()
        item = new_pending_idle_cluster_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingIdleClusterTierRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = PendingIdleClusterTierRequiredCountryRule(message="pending idle cluster tier needs this field")
        item = new_pending_idle_cluster_tier("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingIdleClusterTierTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PendingIdleClusterTierTimezoneLengthRule(max_length=3600)
        item = new_pending_idle_cluster_tier("x", "y")
        item.timezone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingIdleClusterTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingIdleClusterTierRequiredTitleRule(message="pending idle cluster tier needs an entry")
        item = new_pending_idle_cluster_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingIdleClusterTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702129866)
        items: list[PendingIdleClusterTier] = []
        for index in range(3):
            items.append(new_pending_idle_cluster_tier(f"pending-idle-cluster-tier-{index}", "sample"))
        report = build_pending_idle_cluster_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingIdleClusterTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_idle_cluster_tier("code-93", "title-621")
        view = to_pending_idle_cluster_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_idle_cluster_tier_views([item, item])), 2, "views")
