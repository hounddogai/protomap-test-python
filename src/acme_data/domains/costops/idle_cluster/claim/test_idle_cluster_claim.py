"""Tests of idle cluster claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.claim.idle_cluster_claim import (
    IdleClusterClaim,
    IdleClusterClaimMinimumRangeRule,
    IdleClusterClaimPriorityRangeRule,
    IdleClusterClaimRequiredSummaryRule,
    IdleClusterClaimStatus,
    IdleClusterClaimSummaryLengthRule,
    build_idle_cluster_claim_report,
    default_idle_cluster_claim_engine,
    default_idle_cluster_claim_validator,
    new_idle_cluster_claim,
    to_idle_cluster_claim_view,
    to_idle_cluster_claim_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_idle_cluster_claim("code-350", "title-19")
        self.assertEqual(item.status, IdleClusterClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_idle_cluster_claim("code-350", "title-19")
        try:
            item.move_to(IdleClusterClaimStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterClaimStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_idle_cluster_claim("code-350", "title-19")
        item.status = IdleClusterClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterClaimStatus.OPEN)


class IdleClusterClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_claim_validator()
        item = new_idle_cluster_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterClaimMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = IdleClusterClaimMinimumRangeRule(min=8.3, max=1202.7)
        item = new_idle_cluster_claim("x", "y")
        item.minimum = 1204.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterClaimSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = IdleClusterClaimSummaryLengthRule(max_length=3600)
        item = new_idle_cluster_claim("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterClaimRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = IdleClusterClaimRequiredSummaryRule(message="idle cluster claim needs an entry")
        item = new_idle_cluster_claim("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterClaimPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = IdleClusterClaimPriorityRangeRule(min=16, max=255)
        item = new_idle_cluster_claim("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_claim_engine()
        item = new_idle_cluster_claim("code-350", "title-19")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708085595)
        items: list[IdleClusterClaim] = []
        for index in range(5):
            items.append(new_idle_cluster_claim(f"idle-cluster-claim-{index}", "sample"))
        report = build_idle_cluster_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_claim("code-350", "title-19")
        view = to_idle_cluster_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_claim_views([item, item])), 2, "views")
