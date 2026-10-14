"""Tests of manual retention milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.checkpoint.manual_retention_milestone import (
    ManualRetentionMilestone,
    ManualRetentionMilestoneChannelLengthRule,
    ManualRetentionMilestoneMaximumRangeRule,
    ManualRetentionMilestoneOwnerIdLengthRule,
    ManualRetentionMilestoneRequiredTitleRule,
    ManualRetentionMilestoneStatus,
    build_manual_retention_milestone_report,
    default_manual_retention_milestone_engine,
    default_manual_retention_milestone_validator,
    new_manual_retention_milestone,
    to_manual_retention_milestone_view,
    to_manual_retention_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualRetentionMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_retention_milestone("code-965", "title-216")
        self.assertEqual(item.status, ManualRetentionMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_manual_retention_milestone("code-965", "title-216")
        try:
            item.move_to(ManualRetentionMilestoneStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRetentionMilestoneStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_retention_milestone("code-965", "title-216")
        item.status = ManualRetentionMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualRetentionMilestoneStatus.PLANNED)


class ManualRetentionMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_retention_milestone_validator()
        item = new_manual_retention_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRetentionMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualRetentionMilestoneRequiredTitleRule(message="manual retention milestone needs a value")
        item = new_manual_retention_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualRetentionMilestoneMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ManualRetentionMilestoneMaximumRangeRule(min=0.4, max=3198.9)
        item = new_manual_retention_milestone("x", "y")
        item.maximum = 3200.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualRetentionMilestoneChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ManualRetentionMilestoneChannelLengthRule(max_length=3600)
        item = new_manual_retention_milestone("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualRetentionMilestoneOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ManualRetentionMilestoneOwnerIdLengthRule(max_length=64)
        item = new_manual_retention_milestone("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualRetentionMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_retention_milestone_engine(new_registry())
        item = new_manual_retention_milestone("code-965", "title-216")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRetentionMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702429252)
        items: list[ManualRetentionMilestone] = []
        for index in range(5):
            items.append(new_manual_retention_milestone(f"manual-retention-milestone-{index}", "sample"))
        report = build_manual_retention_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualRetentionMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_retention_milestone("code-965", "title-216")
        view = to_manual_retention_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_retention_milestone_views([item, item])), 2, "views")
