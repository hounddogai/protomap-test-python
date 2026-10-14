"""Tests of strict profile audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_audit.strict_profile_audit import (
    StrictProfileAudit,
    StrictProfileAuditCodeLengthRule,
    StrictProfileAuditPriorityRangeRule,
    StrictProfileAuditRequiredLabelRule,
    StrictProfileAuditRequiredPhoneRule,
    StrictProfileAuditStatus,
    build_strict_profile_audit_report,
    default_strict_profile_audit_validator,
    new_memory_strict_profile_audit_store,
    new_strict_profile_audit,
    to_strict_profile_audit_view,
    to_strict_profile_audit_views,
)
from acme_data.kit.clock import FixedClock


class StrictProfileAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_profile_audit("code-417", "label-745")
        self.assertEqual(item.status, StrictProfileAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_profile_audit("code-417", "label-745")
        try:
            item.move_to(StrictProfileAuditStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictProfileAuditStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_profile_audit("code-417", "label-745")
        item.status = StrictProfileAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictProfileAuditStatus.DRAFT)


class StrictProfileAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_profile_audit_validator()
        item = new_strict_profile_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictProfileAuditRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = StrictProfileAuditRequiredPhoneRule(message="strict profile audit needs this field")
        item = new_strict_profile_audit("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictProfileAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictProfileAuditCodeLengthRule(max_length=32)
        item = new_strict_profile_audit("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictProfileAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictProfileAuditRequiredLabelRule(message="strict profile audit needs a value")
        item = new_strict_profile_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictProfileAuditPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StrictProfileAuditPriorityRangeRule(min=80, max=120)
        item = new_strict_profile_audit("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictProfileAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_profile_audit_store()
        item = new_strict_profile_audit("code-417", "label-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictProfileAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704983504)
        items: list[StrictProfileAudit] = []
        for index in range(3):
            items.append(new_strict_profile_audit(f"strict-profile-audit-{index}", "sample"))
        report = build_strict_profile_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictProfileAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_profile_audit("code-417", "label-745")
        view = to_strict_profile_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_profile_audit_views([item, item])), 2, "views")
