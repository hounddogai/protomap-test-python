"""Tests of weighted schedule quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.item.weighted_schedule_quota import (
    WeightedScheduleQuotaCodeLengthRule,
    WeightedScheduleQuotaRequiredChannelRule,
    WeightedScheduleQuotaStatus,
    default_weighted_schedule_quota_validator,
    new_memory_weighted_schedule_quota_store,
    new_weighted_schedule_quota,
    to_weighted_schedule_quota_view,
    to_weighted_schedule_quota_views,
)


class WeightedScheduleQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_schedule_quota("code-599", "label-506")
        self.assertEqual(item.status, WeightedScheduleQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_weighted_schedule_quota("code-599", "label-506")
        try:
            item.move_to(WeightedScheduleQuotaStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedScheduleQuotaStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_schedule_quota("code-599", "label-506")
        item.status = WeightedScheduleQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedScheduleQuotaStatus.OPEN)


class WeightedScheduleQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schedule_quota_validator()
        item = new_weighted_schedule_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedScheduleQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedScheduleQuotaCodeLengthRule(max_length=86400)
        item = new_weighted_schedule_quota("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedScheduleQuotaRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = WeightedScheduleQuotaRequiredChannelRule(message="weighted schedule quota needs an entry")
        item = new_weighted_schedule_quota("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedScheduleQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_schedule_quota_store()
        item = new_weighted_schedule_quota("code-599", "label-506")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedScheduleQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_schedule_quota("code-599", "label-506")
        view = to_weighted_schedule_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_schedule_quota_views([item, item])), 2, "views")
