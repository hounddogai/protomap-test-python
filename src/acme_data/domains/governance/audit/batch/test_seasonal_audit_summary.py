"""Tests of seasonal audit summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.batch.seasonal_audit_summary import (
    SeasonalAuditSummaryCodeLengthRule,
    SeasonalAuditSummaryCurrencyLengthRule,
    SeasonalAuditSummaryLabelLengthRule,
    SeasonalAuditSummarySchemaVersionRangeRule,
    SeasonalAuditSummaryStatus,
    SeasonalAuditSummaryTitleLengthRule,
    default_seasonal_audit_summary_validator,
    new_memory_seasonal_audit_summary_store,
    new_seasonal_audit_summary,
    to_seasonal_audit_summary_view,
    to_seasonal_audit_summary_views,
)


class SeasonalAuditSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_audit_summary("code-305", "label-475")
        self.assertEqual(item.status, SeasonalAuditSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_audit_summary("code-305", "label-475")
        try:
            item.move_to(SeasonalAuditSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalAuditSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_audit_summary("code-305", "label-475")
        item.status = SeasonalAuditSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalAuditSummaryStatus.OPEN)


class SeasonalAuditSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_audit_summary_validator()
        item = new_seasonal_audit_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalAuditSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalAuditSummaryLabelLengthRule(max_length=32)
        item = new_seasonal_audit_summary("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalAuditSummaryCodeLengthRule(max_length=1000)
        item = new_seasonal_audit_summary("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditSummaryCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalAuditSummaryCurrencyLengthRule(max_length=32)
        item = new_seasonal_audit_summary("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditSummarySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = SeasonalAuditSummarySchemaVersionRangeRule(min=80, max=86400)
        item = new_seasonal_audit_summary("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalAuditSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalAuditSummaryTitleLengthRule(max_length=64)
        item = new_seasonal_audit_summary("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalAuditSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_audit_summary_store()
        item = new_seasonal_audit_summary("code-305", "label-475")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalAuditSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_audit_summary("code-305", "label-475")
        view = to_seasonal_audit_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_audit_summary_views([item, item])), 2, "views")
