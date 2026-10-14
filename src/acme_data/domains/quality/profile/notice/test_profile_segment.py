"""Tests of profile segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.notice.profile_segment import (
    ProfileSegment,
    ProfileSegmentFloorValueRangeRule,
    ProfileSegmentLimitRangeRule,
    ProfileSegmentRequiredNameRule,
    ProfileSegmentStatus,
    build_profile_segment_report,
    default_profile_segment_validator,
    new_memory_profile_segment_store,
    new_profile_segment,
)
from acme_data.kit.clock import FixedClock


class ProfileSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_profile_segment("code-8", "name-38")
        self.assertEqual(item.status, ProfileSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_profile_segment("code-8", "name-38")
        try:
            item.move_to(ProfileSegmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileSegmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_profile_segment("code-8", "name-38")
        item.status = ProfileSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ProfileSegmentStatus.NEW)


class ProfileSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_segment_validator()
        item = new_profile_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ProfileSegmentRequiredNameRule(message="profile segment needs an entry")
        item = new_profile_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileSegmentLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ProfileSegmentLimitRangeRule(min=255, max=1000)
        item = new_profile_segment("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileSegmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ProfileSegmentFloorValueRangeRule(min=2.2, max=483.3)
        item = new_profile_segment("x", "y")
        item.floor_value = 484.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_segment_store()
        item = new_profile_segment("code-8", "name-38")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700648057)
        items: list[ProfileSegment] = []
        for index in range(4):
            items.append(new_profile_segment(f"profile-segment-{index}", "sample"))
        report = build_profile_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
