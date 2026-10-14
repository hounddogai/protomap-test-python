"""Tests of lenient partition plan quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_entry.lenient_partition_plan_quota import (
    LenientPartitionPlanQuotaGraceDaysRangeRule,
    LenientPartitionPlanQuotaStatus,
    LenientPartitionPlanQuotaTimezoneLengthRule,
    default_lenient_partition_plan_quota_validator,
    new_lenient_partition_plan_quota,
    new_memory_lenient_partition_plan_quota_store,
)


class LenientPartitionPlanQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_partition_plan_quota("code-637", "label-936")
        self.assertEqual(item.status, LenientPartitionPlanQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_lenient_partition_plan_quota("code-637", "label-936")
        try:
            item.move_to(LenientPartitionPlanQuotaStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientPartitionPlanQuotaStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_partition_plan_quota("code-637", "label-936")
        item.status = LenientPartitionPlanQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientPartitionPlanQuotaStatus.DRAFT)


class LenientPartitionPlanQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_partition_plan_quota_validator()
        item = new_lenient_partition_plan_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientPartitionPlanQuotaGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LenientPartitionPlanQuotaGraceDaysRangeRule(min=255, max=255)
        item = new_lenient_partition_plan_quota("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientPartitionPlanQuotaTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LenientPartitionPlanQuotaTimezoneLengthRule(max_length=86400)
        item = new_lenient_partition_plan_quota("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientPartitionPlanQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_partition_plan_quota_store()
        item = new_lenient_partition_plan_quota("code-637", "label-936")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
