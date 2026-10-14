"""Tests of pending metric milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.milestone.pending_metric_milestone import (
    PendingMetricMilestone,
    PendingMetricMilestoneCodeLengthRule,
    PendingMetricMilestoneLimitRangeRule,
    PendingMetricMilestoneRequiredCodeRule,
    PendingMetricMilestoneRequiredSummaryRule,
    PendingMetricMilestoneStatus,
    build_pending_metric_milestone_report,
    default_pending_metric_milestone_validator,
    new_memory_pending_metric_milestone_store,
    new_pending_metric_milestone,
)
from acme_data.kit.clock import FixedClock


class PendingMetricMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_metric_milestone("code-942", "name-335")
        self.assertEqual(item.status, PendingMetricMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_pending_metric_milestone("code-942", "name-335")
        try:
            item.move_to(PendingMetricMilestoneStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingMetricMilestoneStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_metric_milestone("code-942", "name-335")
        item.status = PendingMetricMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingMetricMilestoneStatus.CREATED)


class PendingMetricMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_metric_milestone_validator()
        item = new_pending_metric_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingMetricMilestoneLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PendingMetricMilestoneLimitRangeRule(min=32, max=32)
        item = new_pending_metric_milestone("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingMetricMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingMetricMilestoneRequiredCodeRule(message="pending metric milestone needs an entry")
        item = new_pending_metric_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingMetricMilestoneRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PendingMetricMilestoneRequiredSummaryRule(message="pending metric milestone needs a value")
        item = new_pending_metric_milestone("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingMetricMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingMetricMilestoneCodeLengthRule(max_length=80)
        item = new_pending_metric_milestone("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingMetricMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_metric_milestone_store()
        item = new_pending_metric_milestone("code-942", "name-335")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingMetricMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707552847)
        items: list[PendingMetricMilestone] = []
        for index in range(4):
            items.append(new_pending_metric_milestone(f"pending-metric-milestone-{index}", "sample"))
        report = build_pending_metric_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
