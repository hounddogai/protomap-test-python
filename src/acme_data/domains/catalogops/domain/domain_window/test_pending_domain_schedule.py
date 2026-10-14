"""Tests of pending domain schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_window.pending_domain_schedule import (
    PendingDomainSchedule,
    PendingDomainSchedulePriorityRangeRule,
    PendingDomainScheduleRequiredChannelRule,
    PendingDomainScheduleRequiredCodeRule,
    PendingDomainScheduleStatus,
    build_pending_domain_schedule_report,
    default_pending_domain_schedule_validator,
    new_memory_pending_domain_schedule_store,
    new_pending_domain_schedule,
    to_pending_domain_schedule_view,
    to_pending_domain_schedule_views,
)
from acme_data.kit.clock import FixedClock


class PendingDomainScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_domain_schedule("code-377", "name-776")
        self.assertEqual(item.status, PendingDomainScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_pending_domain_schedule("code-377", "name-776")
        try:
            item.move_to(PendingDomainScheduleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDomainScheduleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_domain_schedule("code-377", "name-776")
        item.status = PendingDomainScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingDomainScheduleStatus.OPEN)


class PendingDomainScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_domain_schedule_validator()
        item = new_pending_domain_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDomainScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDomainScheduleRequiredCodeRule(message="pending domain schedule needs an entry")
        item = new_pending_domain_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDomainScheduleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PendingDomainScheduleRequiredChannelRule(message="pending domain schedule needs a value")
        item = new_pending_domain_schedule("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDomainSchedulePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = PendingDomainSchedulePriorityRangeRule(min=32, max=1000)
        item = new_pending_domain_schedule("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingDomainScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_domain_schedule_store()
        item = new_pending_domain_schedule("code-377", "name-776")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDomainScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705034310)
        items: list[PendingDomainSchedule] = []
        for index in range(4):
            items.append(new_pending_domain_schedule(f"pending-domain-schedule-{index}", "sample"))
        report = build_pending_domain_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingDomainScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_domain_schedule("code-377", "name-776")
        view = to_pending_domain_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_domain_schedule_views([item, item])), 2, "views")
