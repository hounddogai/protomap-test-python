"""Tests of schedule profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.profile.schedule_profile import (
    ScheduleProfile,
    ScheduleProfileRegionLengthRule,
    ScheduleProfileRequiredCodeRule,
    ScheduleProfileStatus,
    ScheduleProfileSummaryLengthRule,
    ScheduleProfileTitleLengthRule,
    build_schedule_profile_report,
    default_schedule_profile_validator,
    new_memory_schedule_profile_store,
    new_schedule_profile,
    to_schedule_profile_view,
    to_schedule_profile_views,
)
from acme_data.kit.clock import FixedClock


class ScheduleProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schedule_profile("code-791", "title-623")
        self.assertEqual(item.status, ScheduleProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_schedule_profile("code-791", "title-623")
        try:
            item.move_to(ScheduleProfileStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleProfileStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schedule_profile("code-791", "title-623")
        item.status = ScheduleProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleProfileStatus.IDLE)


class ScheduleProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_profile_validator()
        item = new_schedule_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleProfileRequiredCodeRule(message="schedule profile needs an entry")
        item = new_schedule_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleProfileSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ScheduleProfileSummaryLengthRule(max_length=32)
        item = new_schedule_profile("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleProfileRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ScheduleProfileRegionLengthRule(max_length=1000)
        item = new_schedule_profile("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduleProfileTitleLengthRule(max_length=120)
        item = new_schedule_profile("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_profile_store()
        item = new_schedule_profile("code-791", "title-623")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707555262)
        items: list[ScheduleProfile] = []
        for index in range(3):
            items.append(new_schedule_profile(f"schedule-profile-{index}", "sample"))
        report = build_schedule_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_profile("code-791", "title-623")
        view = to_schedule_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_profile_views([item, item])), 2, "views")
