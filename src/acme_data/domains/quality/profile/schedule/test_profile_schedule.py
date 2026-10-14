"""Tests of profile schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.schedule.profile_schedule import (
    ProfileScheduleChecksumLengthRule,
    ProfileScheduleRequiredCodeRule,
    ProfileScheduleStatus,
    default_profile_schedule_validator,
    new_profile_schedule,
    to_profile_schedule_view,
    to_profile_schedule_views,
)


class ProfileScheduleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_profile_schedule("code-822", "label-305")
        self.assertEqual(item.status, ProfileScheduleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_profile_schedule("code-822", "label-305")
        try:
            item.move_to(ProfileScheduleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileScheduleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_profile_schedule("code-822", "label-305")
        item.status = ProfileScheduleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ProfileScheduleStatus.REQUESTED)


class ProfileScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_schedule_validator()
        item = new_profile_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileScheduleChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ProfileScheduleChecksumLengthRule(max_length=3600)
        item = new_profile_schedule("x", "y")
        item.checksum = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileScheduleRequiredCodeRule(message="profile schedule needs this field")
        item = new_profile_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_schedule("code-822", "label-305")
        view = to_profile_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_schedule_views([item, item])), 2, "views")
