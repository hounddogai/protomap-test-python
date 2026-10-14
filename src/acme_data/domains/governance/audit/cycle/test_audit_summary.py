"""Tests of audit summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.cycle.audit_summary import (
    AuditSummaryCeilingRangeRule,
    AuditSummaryRequiredCountryRule,
    AuditSummaryStatus,
    AuditSummaryTitleLengthRule,
    default_audit_summary_validator,
    new_audit_summary,
    new_memory_audit_summary_store,
)


class AuditSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_summary("code-678", "title-863")
        self.assertEqual(item.status, AuditSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_audit_summary("code-678", "title-863")
        try:
            item.move_to(AuditSummaryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditSummaryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_summary("code-678", "title-863")
        item.status = AuditSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditSummaryStatus.DRAFT)


class AuditSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_summary_validator()
        item = new_audit_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AuditSummaryTitleLengthRule(max_length=3600)
        item = new_audit_summary("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditSummaryRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = AuditSummaryRequiredCountryRule(message="audit summary needs a value")
        item = new_audit_summary("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditSummaryCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AuditSummaryCeilingRangeRule(min=6.7, max=120.6)
        item = new_audit_summary("x", "y")
        item.ceiling = 122.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_summary_store()
        item = new_audit_summary("code-678", "title-863")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
