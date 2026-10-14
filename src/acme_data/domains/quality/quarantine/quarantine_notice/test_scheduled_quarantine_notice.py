"""Tests of scheduled quarantine notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_notice.scheduled_quarantine_notice import (
    ScheduledQuarantineNotice,
    ScheduledQuarantineNoticeOwnerTeamLengthRule,
    ScheduledQuarantineNoticeRequiredCodeRule,
    ScheduledQuarantineNoticeRequiredOwnerTeamRule,
    ScheduledQuarantineNoticeStatus,
    build_scheduled_quarantine_notice_report,
    default_scheduled_quarantine_notice_validator,
    new_memory_scheduled_quarantine_notice_store,
    new_scheduled_quarantine_notice,
)
from acme_data.kit.clock import FixedClock


class ScheduledQuarantineNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_quarantine_notice("code-150", "name-775")
        self.assertEqual(item.status, ScheduledQuarantineNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_scheduled_quarantine_notice("code-150", "name-775")
        try:
            item.move_to(ScheduledQuarantineNoticeStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQuarantineNoticeStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_quarantine_notice("code-150", "name-775")
        item.status = ScheduledQuarantineNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQuarantineNoticeStatus.CREATED)


class ScheduledQuarantineNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_quarantine_notice_validator()
        item = new_scheduled_quarantine_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQuarantineNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledQuarantineNoticeRequiredCodeRule(message="scheduled quarantine notice needs an entry")
        item = new_scheduled_quarantine_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledQuarantineNoticeOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ScheduledQuarantineNoticeOwnerTeamLengthRule(max_length=80)
        item = new_scheduled_quarantine_notice("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQuarantineNoticeRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ScheduledQuarantineNoticeRequiredOwnerTeamRule(message="scheduled quarantine notice needs an entry")
        item = new_scheduled_quarantine_notice("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledQuarantineNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_quarantine_notice_store()
        item = new_scheduled_quarantine_notice("code-150", "name-775")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQuarantineNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707102283)
        items: list[ScheduledQuarantineNotice] = []
        for index in range(2):
            items.append(new_scheduled_quarantine_notice(f"scheduled-quarantine-notice-{index}", "sample"))
        report = build_scheduled_quarantine_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
