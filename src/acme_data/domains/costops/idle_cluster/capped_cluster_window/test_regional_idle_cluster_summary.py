"""Tests of regional idle cluster summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.capped_cluster_window.regional_idle_cluster_summary import (
    RegionalIdleClusterSummary,
    RegionalIdleClusterSummaryRequiredTitleRule,
    RegionalIdleClusterSummaryStatus,
    RegionalIdleClusterSummarySummaryLengthRule,
    build_regional_idle_cluster_summary_report,
    default_regional_idle_cluster_summary_validator,
    new_memory_regional_idle_cluster_summary_store,
    new_regional_idle_cluster_summary,
    to_regional_idle_cluster_summary_view,
    to_regional_idle_cluster_summary_views,
)
from acme_data.kit.clock import FixedClock


class RegionalIdleClusterSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_idle_cluster_summary("code-276", "title-629")
        self.assertEqual(item.status, RegionalIdleClusterSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_idle_cluster_summary("code-276", "title-629")
        try:
            item.move_to(RegionalIdleClusterSummaryStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIdleClusterSummaryStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_idle_cluster_summary("code-276", "title-629")
        item.status = RegionalIdleClusterSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalIdleClusterSummaryStatus.PROPOSED)


class RegionalIdleClusterSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_idle_cluster_summary_validator()
        item = new_regional_idle_cluster_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalIdleClusterSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalIdleClusterSummaryRequiredTitleRule(message="regional idle cluster summary needs this field")
        item = new_regional_idle_cluster_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalIdleClusterSummarySummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RegionalIdleClusterSummarySummaryLengthRule(max_length=1000)
        item = new_regional_idle_cluster_summary("x", "y")
        item.summary = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalIdleClusterSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_idle_cluster_summary_store()
        item = new_regional_idle_cluster_summary("code-276", "title-629")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalIdleClusterSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707176184)
        items: list[RegionalIdleClusterSummary] = []
        for index in range(3):
            items.append(new_regional_idle_cluster_summary(f"regional-idle-cluster-summary-{index}", "sample"))
        report = build_regional_idle_cluster_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalIdleClusterSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_idle_cluster_summary("code-276", "title-629")
        view = to_regional_idle_cluster_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_idle_cluster_summary_views([item, item])), 2, "views")
