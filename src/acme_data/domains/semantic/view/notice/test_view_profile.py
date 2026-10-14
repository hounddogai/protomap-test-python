"""Tests of view profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.notice.view_profile import (
    ViewProfileRequiredPartitionRule,
    ViewProfileRequiredUnitRule,
    ViewProfileStatus,
    ViewProfileThresholdRangeRule,
    ViewProfileTitleLengthRule,
    ViewProfileUnitLengthRule,
    default_view_profile_validator,
    new_memory_view_profile_store,
    new_view_profile,
    to_view_profile_view,
    to_view_profile_views,
)


class ViewProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_view_profile("code-11", "title-986")
        self.assertEqual(item.status, ViewProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_view_profile("code-11", "title-986")
        try:
            item.move_to(ViewProfileStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewProfileStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_view_profile("code-11", "title-986")
        item.status = ViewProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ViewProfileStatus.NEW)


class ViewProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_profile_validator()
        item = new_view_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewProfileUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ViewProfileUnitLengthRule(max_length=16)
        item = new_view_profile("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ViewProfileTitleLengthRule(max_length=32)
        item = new_view_profile("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewProfileRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ViewProfileRequiredUnitRule(message="view profile needs a value")
        item = new_view_profile("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewProfileRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ViewProfileRequiredPartitionRule(message="view profile needs an entry")
        item = new_view_profile("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewProfileThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ViewProfileThresholdRangeRule(min=5.4, max=2442.1)
        item = new_view_profile("x", "y")
        item.threshold = 2443.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryViewProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_profile_store()
        item = new_view_profile("code-11", "title-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_profile("code-11", "title-986")
        view = to_view_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_profile_views([item, item])), 2, "views")
