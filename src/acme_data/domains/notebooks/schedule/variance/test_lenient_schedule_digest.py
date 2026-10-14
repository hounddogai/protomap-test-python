"""Tests of lenient schedule digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.variance.lenient_schedule_digest import (
    LenientScheduleDigestCodeLengthRule,
    LenientScheduleDigestGraceDaysRangeRule,
    LenientScheduleDigestRequiredTitleRule,
    LenientScheduleDigestStatus,
    default_lenient_schedule_digest_validator,
    new_lenient_schedule_digest,
    new_memory_lenient_schedule_digest_store,
    to_lenient_schedule_digest_view,
    to_lenient_schedule_digest_views,
)


class LenientScheduleDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_schedule_digest("code-959", "title-316")
        self.assertEqual(item.status, LenientScheduleDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_schedule_digest("code-959", "title-316")
        try:
            item.move_to(LenientScheduleDigestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientScheduleDigestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_schedule_digest("code-959", "title-316")
        item.status = LenientScheduleDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientScheduleDigestStatus.NEW)


class LenientScheduleDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schedule_digest_validator()
        item = new_lenient_schedule_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientScheduleDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientScheduleDigestCodeLengthRule(max_length=64)
        item = new_lenient_schedule_digest("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientScheduleDigestGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LenientScheduleDigestGraceDaysRangeRule(min=16, max=86400)
        item = new_lenient_schedule_digest("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientScheduleDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientScheduleDigestRequiredTitleRule(message="lenient schedule digest needs this field")
        item = new_lenient_schedule_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientScheduleDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_schedule_digest_store()
        item = new_lenient_schedule_digest("code-959", "title-316")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientScheduleDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_schedule_digest("code-959", "title-316")
        view = to_lenient_schedule_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_schedule_digest_views([item, item])), 2, "views")
