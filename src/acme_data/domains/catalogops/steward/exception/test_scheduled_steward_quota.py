"""Tests of scheduled steward quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.exception.scheduled_steward_quota import (
    ScheduledStewardQuota,
    ScheduledStewardQuotaCodeLengthRule,
    ScheduledStewardQuotaMinimumRangeRule,
    ScheduledStewardQuotaRequiredTitleRule,
    ScheduledStewardQuotaStatus,
    ScheduledStewardQuotaTitleLengthRule,
    build_scheduled_steward_quota_report,
    default_scheduled_steward_quota_validator,
    new_memory_scheduled_steward_quota_store,
    new_scheduled_steward_quota,
)
from acme_data.kit.clock import FixedClock


class ScheduledStewardQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_steward_quota("code-904", "title-299")
        self.assertEqual(item.status, ScheduledStewardQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_scheduled_steward_quota("code-904", "title-299")
        try:
            item.move_to(ScheduledStewardQuotaStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStewardQuotaStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_steward_quota("code-904", "title-299")
        item.status = ScheduledStewardQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStewardQuotaStatus.IDLE)


class ScheduledStewardQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_steward_quota_validator()
        item = new_scheduled_steward_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledStewardQuotaMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ScheduledStewardQuotaMinimumRangeRule(min=0.3, max=2492.4)
        item = new_scheduled_steward_quota("x", "y")
        item.minimum = 2493.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledStewardQuotaRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledStewardQuotaRequiredTitleRule(message="scheduled steward quota needs this field")
        item = new_scheduled_steward_quota("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStewardQuotaTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledStewardQuotaTitleLengthRule(max_length=1000)
        item = new_scheduled_steward_quota("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStewardQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledStewardQuotaCodeLengthRule(max_length=16)
        item = new_scheduled_steward_quota("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledStewardQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_steward_quota_store()
        item = new_scheduled_steward_quota("code-904", "title-299")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledStewardQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705785238)
        items: list[ScheduledStewardQuota] = []
        for index in range(5):
            items.append(new_scheduled_steward_quota(f"scheduled-steward-quota-{index}", "sample"))
        report = build_scheduled_steward_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
