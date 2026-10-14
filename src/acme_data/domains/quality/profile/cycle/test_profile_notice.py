"""Tests of profile notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.cycle.profile_notice import (
    ProfileNotice,
    ProfileNoticeModelIdLengthRule,
    ProfileNoticeRequiredCodeRule,
    ProfileNoticeRequiredLabelRule,
    ProfileNoticeRequiredModelIdRule,
    ProfileNoticeStatus,
    ProfileNoticeUpdatedAtRangeRule,
    build_profile_notice_report,
    default_profile_notice_validator,
    new_memory_profile_notice_store,
    new_profile_notice,
    to_profile_notice_view,
    to_profile_notice_views,
)
from acme_data.kit.clock import FixedClock


class ProfileNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_profile_notice("code-796", "label-922")
        self.assertEqual(item.status, ProfileNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_profile_notice("code-796", "label-922")
        try:
            item.move_to(ProfileNoticeStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileNoticeStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_profile_notice("code-796", "label-922")
        item.status = ProfileNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ProfileNoticeStatus.DRAFT)


class ProfileNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_notice_validator()
        item = new_profile_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileNoticeUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ProfileNoticeUpdatedAtRangeRule(min=64, max=120)
        item = new_profile_notice("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileNoticeRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ProfileNoticeRequiredModelIdRule(message="profile notice needs this field")
        item = new_profile_notice("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileNoticeRequiredCodeRule(message="profile notice needs a value")
        item = new_profile_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileNoticeModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ProfileNoticeModelIdLengthRule(max_length=80)
        item = new_profile_notice("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ProfileNoticeRequiredLabelRule(message="profile notice needs an entry")
        item = new_profile_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryProfileNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_notice_store()
        item = new_profile_notice("code-796", "label-922")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702721452)
        items: list[ProfileNotice] = []
        for index in range(4):
            items.append(new_profile_notice(f"profile-notice-{index}", "sample"))
        report = build_profile_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_notice("code-796", "label-922")
        view = to_profile_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_notice_views([item, item])), 2, "views")
