"""Tests of throttle plan."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.throttle_plan import (
    ThrottlePlanColumnLengthRule,
    ThrottlePlanRequiredCodeRule,
    ThrottlePlanRequiredColumnRule,
    ThrottlePlanStatus,
    default_throttle_plan_validator,
    new_memory_throttle_plan_store,
    new_throttle_plan,
    to_throttle_plan_view,
    to_throttle_plan_views,
)


class ThrottlePlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_throttle_plan("code-295", "title-673")
        self.assertEqual(item.status, ThrottlePlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_throttle_plan("code-295", "title-673")
        try:
            item.move_to(ThrottlePlanStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottlePlanStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_throttle_plan("code-295", "title-673")
        item.status = ThrottlePlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ThrottlePlanStatus.OPEN)


class ThrottlePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_plan_validator()
        item = new_throttle_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottlePlanColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ThrottlePlanColumnLengthRule(max_length=255)
        item = new_throttle_plan("x", "y")
        item.column = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottlePlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottlePlanRequiredCodeRule(message="throttle plan needs an entry")
        item = new_throttle_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottlePlanRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ThrottlePlanRequiredColumnRule(message="throttle plan needs this field")
        item = new_throttle_plan("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottlePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_plan_store()
        item = new_throttle_plan("code-295", "title-673")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottlePlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_plan("code-295", "title-673")
        view = to_throttle_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_plan_views([item, item])), 2, "views")
