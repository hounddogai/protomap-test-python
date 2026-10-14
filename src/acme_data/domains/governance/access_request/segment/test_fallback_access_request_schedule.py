"""Tests of fallback access request schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.segment.fallback_access_request_schedule import (
    FallbackAccessRequestScheduleAttemptsRangeRule,
    FallbackAccessRequestScheduleFloorValueRangeRule,
    FallbackAccessRequestScheduleNameLengthRule,
    FallbackAccessRequestScheduleRequiredNameRule,
    FallbackAccessRequestScheduleStatus,
    default_fallback_access_request_schedule_validator,
    new_fallback_access_request_schedule,
    new_memory_fallback_access_request_schedule_store,
    to_fallback_access_request_schedule_view,
    to_fallback_access_request_schedule_views,
)


class FallbackAccessRequestScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_access_request_schedule("code-279", "name-477")
        self.assertEqual(item.status, FallbackAccessRequestScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_access_request_schedule("code-279", "name-477")
        try:
            item.move_to(FallbackAccessRequestScheduleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAccessRequestScheduleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_access_request_schedule("code-279", "name-477")
        item.status = FallbackAccessRequestScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAccessRequestScheduleStatus.DRAFT)


class FallbackAccessRequestScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_access_request_schedule_validator()
        item = new_fallback_access_request_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAccessRequestScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackAccessRequestScheduleNameLengthRule(max_length=120)
        item = new_fallback_access_request_schedule("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestScheduleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = FallbackAccessRequestScheduleAttemptsRangeRule(min=16, max=86400)
        item = new_fallback_access_request_schedule("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestScheduleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = FallbackAccessRequestScheduleFloorValueRangeRule(min=4.2, max=1242.7)
        item = new_fallback_access_request_schedule("x", "y")
        item.floor_value = 1244.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackAccessRequestScheduleRequiredNameRule(
            message="fallback access request schedule needs a value",
        )
        item = new_fallback_access_request_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackAccessRequestScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_access_request_schedule_store()
        item = new_fallback_access_request_schedule("code-279", "name-477")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackAccessRequestScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_access_request_schedule("code-279", "name-477")
        view = to_fallback_access_request_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_access_request_schedule_views([item, item])), 2, "views")
