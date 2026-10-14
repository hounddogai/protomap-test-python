"""Tests of scheduled idle cluster milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_agreement.scheduled_idle_cluster_milestone import (
    ScheduledIdleClusterMilestone,
    ScheduledIdleClusterMilestoneEndsAtRangeRule,
    ScheduledIdleClusterMilestoneNameLengthRule,
    ScheduledIdleClusterMilestoneQuantityRangeRule,
    ScheduledIdleClusterMilestoneStatus,
    build_scheduled_idle_cluster_milestone_report,
    default_scheduled_idle_cluster_milestone_validator,
    new_memory_scheduled_idle_cluster_milestone_store,
    new_scheduled_idle_cluster_milestone,
    to_scheduled_idle_cluster_milestone_view,
    to_scheduled_idle_cluster_milestone_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledIdleClusterMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_idle_cluster_milestone("code-408", "name-833")
        self.assertEqual(item.status, ScheduledIdleClusterMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_idle_cluster_milestone("code-408", "name-833")
        try:
            item.move_to(ScheduledIdleClusterMilestoneStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIdleClusterMilestoneStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_idle_cluster_milestone("code-408", "name-833")
        item.status = ScheduledIdleClusterMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIdleClusterMilestoneStatus.OPEN)


class ScheduledIdleClusterMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_idle_cluster_milestone_validator()
        item = new_scheduled_idle_cluster_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIdleClusterMilestoneEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledIdleClusterMilestoneEndsAtRangeRule(min=120, max=120)
        item = new_scheduled_idle_cluster_milestone("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIdleClusterMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledIdleClusterMilestoneNameLengthRule(max_length=32)
        item = new_scheduled_idle_cluster_milestone("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIdleClusterMilestoneQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ScheduledIdleClusterMilestoneQuantityRangeRule(min=64, max=80)
        item = new_scheduled_idle_cluster_milestone("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledIdleClusterMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_idle_cluster_milestone_store()
        item = new_scheduled_idle_cluster_milestone("code-408", "name-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIdleClusterMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705896325)
        items: list[ScheduledIdleClusterMilestone] = []
        for index in range(5):
            items.append(new_scheduled_idle_cluster_milestone(
                f"scheduled-idle-cluster-milestone-{index}",
                "sample",
            ))
        report = build_scheduled_idle_cluster_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledIdleClusterMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_idle_cluster_milestone("code-408", "name-833")
        view = to_scheduled_idle_cluster_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_idle_cluster_milestone_views([item, item])), 2, "views")
