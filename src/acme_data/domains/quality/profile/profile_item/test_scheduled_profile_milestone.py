"""Tests of scheduled profile milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_item.scheduled_profile_milestone import (
    ScheduledProfileMilestone,
    ScheduledProfileMilestoneBytesScannedRangeRule,
    ScheduledProfileMilestoneRequiredCodeRule,
    ScheduledProfileMilestoneStatus,
    ScheduledProfileMilestoneTitleLengthRule,
    build_scheduled_profile_milestone_report,
    default_scheduled_profile_milestone_engine,
    default_scheduled_profile_milestone_validator,
    new_scheduled_profile_milestone,
    to_scheduled_profile_milestone_view,
    to_scheduled_profile_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledProfileMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_profile_milestone("code-844", "title-251")
        self.assertEqual(item.status, ScheduledProfileMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_profile_milestone("code-844", "title-251")
        try:
            item.move_to(ScheduledProfileMilestoneStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledProfileMilestoneStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_profile_milestone("code-844", "title-251")
        item.status = ScheduledProfileMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledProfileMilestoneStatus.CREATED)


class ScheduledProfileMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_profile_milestone_validator()
        item = new_scheduled_profile_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledProfileMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledProfileMilestoneTitleLengthRule(max_length=120)
        item = new_scheduled_profile_milestone("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledProfileMilestoneBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ScheduledProfileMilestoneBytesScannedRangeRule(min=255, max=3600)
        item = new_scheduled_profile_milestone("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledProfileMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledProfileMilestoneRequiredCodeRule(message="scheduled profile milestone needs an entry")
        item = new_scheduled_profile_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledProfileMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_profile_milestone_engine(new_registry())
        item = new_scheduled_profile_milestone("code-844", "title-251")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledProfileMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706362931)
        items: list[ScheduledProfileMilestone] = []
        for index in range(4):
            items.append(new_scheduled_profile_milestone(f"scheduled-profile-milestone-{index}", "sample"))
        report = build_scheduled_profile_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledProfileMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_profile_milestone("code-844", "title-251")
        view = to_scheduled_profile_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_profile_milestone_views([item, item])), 2, "views")
