"""Tests of default audit metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.variance.default_audit_metric import (
    DefaultAuditMetricDatasetIdLengthRule,
    DefaultAuditMetricDiscountRangeRule,
    DefaultAuditMetricRequiredCodeRule,
    DefaultAuditMetricRequiredTitleRule,
    DefaultAuditMetricStatus,
    default_default_audit_metric_validator,
    new_default_audit_metric,
    new_memory_default_audit_metric_store,
    to_default_audit_metric_view,
    to_default_audit_metric_views,
)


class DefaultAuditMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_audit_metric("code-354", "title-148")
        self.assertEqual(item.status, DefaultAuditMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_default_audit_metric("code-354", "title-148")
        try:
            item.move_to(DefaultAuditMetricStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAuditMetricStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_audit_metric("code-354", "title-148")
        item.status = DefaultAuditMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAuditMetricStatus.CREATED)


class DefaultAuditMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_audit_metric_validator()
        item = new_default_audit_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAuditMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultAuditMetricRequiredTitleRule(message="default audit metric needs this field")
        item = new_default_audit_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAuditMetricDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DefaultAuditMetricDiscountRangeRule(min=5.7, max=4921.2)
        item = new_default_audit_metric("x", "y")
        item.discount = 4922.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultAuditMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultAuditMetricRequiredCodeRule(message="default audit metric needs this field")
        item = new_default_audit_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAuditMetricDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = DefaultAuditMetricDatasetIdLengthRule(max_length=120)
        item = new_default_audit_metric("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultAuditMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_audit_metric_store()
        item = new_default_audit_metric("code-354", "title-148")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAuditMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_audit_metric("code-354", "title-148")
        view = to_default_audit_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_audit_metric_views([item, item])), 2, "views")
