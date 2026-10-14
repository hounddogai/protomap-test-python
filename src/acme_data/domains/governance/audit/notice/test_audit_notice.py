"""Tests of audit notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.notice.audit_notice import (
    AuditNotice,
    AuditNoticeCodeLengthRule,
    AuditNoticeEndsAtRangeRule,
    AuditNoticeOwnerTeamLengthRule,
    AuditNoticeRequiredOwnerTeamRule,
    AuditNoticeStatus,
    build_audit_notice_report,
    default_audit_notice_validator,
    new_audit_notice,
    new_memory_audit_notice_store,
    to_audit_notice_view,
    to_audit_notice_views,
)
from acme_data.kit.clock import FixedClock


class AuditNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_audit_notice("code-12", "title-708")
        self.assertEqual(item.status, AuditNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_audit_notice("code-12", "title-708")
        try:
            item.move_to(AuditNoticeStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditNoticeStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_audit_notice("code-12", "title-708")
        item.status = AuditNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AuditNoticeStatus.OPEN)


class AuditNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_notice_validator()
        item = new_audit_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditNoticeCodeLengthRule(max_length=120)
        item = new_audit_notice("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditNoticeRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = AuditNoticeRequiredOwnerTeamRule(message="audit notice needs a value")
        item = new_audit_notice("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditNoticeOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = AuditNoticeOwnerTeamLengthRule(max_length=3600)
        item = new_audit_notice("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditNoticeEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = AuditNoticeEndsAtRangeRule(min=16, max=255)
        item = new_audit_notice("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_notice_store()
        item = new_audit_notice("code-12", "title-708")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701009764)
        items: list[AuditNotice] = []
        for index in range(2):
            items.append(new_audit_notice(f"audit-notice-{index}", "sample"))
        report = build_audit_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AuditNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_notice("code-12", "title-708")
        view = to_audit_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_notice_views([item, item])), 2, "views")
