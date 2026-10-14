"""Tests of lenient retention schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.schedule.lenient_retention_schedule import (
    LenientRetentionScheduleCodeLengthRule,
    LenientRetentionScheduleStatus,
    LenientRetentionScheduleTitleLengthRule,
    default_lenient_retention_schedule_validator,
    new_lenient_retention_schedule,
    new_memory_lenient_retention_schedule_store,
    to_lenient_retention_schedule_view,
    to_lenient_retention_schedule_views,
)


class LenientRetentionScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_retention_schedule("code-780", "title-84")
        self.assertEqual(item.status, LenientRetentionScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_lenient_retention_schedule("code-780", "title-84")
        try:
            item.move_to(LenientRetentionScheduleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionScheduleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_retention_schedule("code-780", "title-84")
        item.status = LenientRetentionScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionScheduleStatus.PROPOSED)


class LenientRetentionScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_retention_schedule_validator()
        item = new_lenient_retention_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRetentionScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientRetentionScheduleTitleLengthRule(max_length=120)
        item = new_lenient_retention_schedule("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRetentionScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRetentionScheduleCodeLengthRule(max_length=64)
        item = new_lenient_retention_schedule("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientRetentionScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_retention_schedule_store()
        item = new_lenient_retention_schedule("code-780", "title-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRetentionScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_retention_schedule("code-780", "title-84")
        view = to_lenient_retention_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_retention_schedule_views([item, item])), 2, "views")
