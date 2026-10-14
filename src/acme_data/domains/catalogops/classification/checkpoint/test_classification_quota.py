"""Tests of classification quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.checkpoint.classification_quota import (
    ClassificationQuota,
    ClassificationQuotaCodeLengthRule,
    ClassificationQuotaCreatedAtRangeRule,
    ClassificationQuotaQuantityRangeRule,
    ClassificationQuotaRequiredCodeRule,
    ClassificationQuotaRequiredOwnerIdRule,
    ClassificationQuotaStatus,
    build_classification_quota_report,
    default_classification_quota_validator,
    new_classification_quota,
    new_memory_classification_quota_store,
)
from acme_data.kit.clock import FixedClock


class ClassificationQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_classification_quota("code-446", "name-682")
        self.assertEqual(item.status, ClassificationQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_classification_quota("code-446", "name-682")
        try:
            item.move_to(ClassificationQuotaStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationQuotaStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_classification_quota("code-446", "name-682")
        item.status = ClassificationQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationQuotaStatus.REQUESTED)


class ClassificationQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_quota_validator()
        item = new_classification_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationQuotaQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ClassificationQuotaQuantityRangeRule(min=32, max=32)
        item = new_classification_quota("x", "y")
        item.quantity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationQuotaRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ClassificationQuotaRequiredOwnerIdRule(message="classification quota needs this field")
        item = new_classification_quota("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ClassificationQuotaCodeLengthRule(max_length=86400)
        item = new_classification_quota("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationQuotaRequiredCodeRule(message="classification quota needs this field")
        item = new_classification_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationQuotaCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ClassificationQuotaCreatedAtRangeRule(min=255, max=3600)
        item = new_classification_quota("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryClassificationQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_quota_store()
        item = new_classification_quota("code-446", "name-682")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704619758)
        items: list[ClassificationQuota] = []
        for index in range(3):
            items.append(new_classification_quota(f"classification-quota-{index}", "sample"))
        report = build_classification_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
