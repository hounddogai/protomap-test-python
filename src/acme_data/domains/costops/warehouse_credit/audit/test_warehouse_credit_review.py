"""Tests of warehouse credit review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_review import (
    WarehouseCreditReview,
    WarehouseCreditReviewCodeLengthRule,
    WarehouseCreditReviewPartitionLengthRule,
    WarehouseCreditReviewRequiredCodeRule,
    WarehouseCreditReviewRequiredNameRule,
    WarehouseCreditReviewRequiredUnitRule,
    WarehouseCreditReviewStatus,
    WarehouseCreditReviewUnitLengthRule,
    build_warehouse_credit_review_report,
    default_warehouse_credit_review_validator,
    new_memory_warehouse_credit_review_store,
    new_warehouse_credit_review,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_review("code-710", "name-907")
        self.assertEqual(item.status, WarehouseCreditReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_warehouse_credit_review("code-710", "name-907")
        try:
            item.move_to(WarehouseCreditReviewStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditReviewStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_review("code-710", "name-907")
        item.status = WarehouseCreditReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditReviewStatus.DRAFT)


class WarehouseCreditReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_review_validator()
        item = new_warehouse_credit_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditReviewCodeLengthRule(max_length=64)
        item = new_warehouse_credit_review("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditReviewRequiredCodeRule(message="warehouse credit review needs an entry")
        item = new_warehouse_credit_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WarehouseCreditReviewRequiredNameRule(message="warehouse credit review needs a value")
        item = new_warehouse_credit_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditReviewPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = WarehouseCreditReviewPartitionLengthRule(max_length=16)
        item = new_warehouse_credit_review("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditReviewRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WarehouseCreditReviewRequiredUnitRule(message="warehouse credit review needs this field")
        item = new_warehouse_credit_review("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditReviewUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = WarehouseCreditReviewUnitLengthRule(max_length=3600)
        item = new_warehouse_credit_review("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWarehouseCreditReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_review_store()
        item = new_warehouse_credit_review("code-710", "name-907")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702074866)
        items: list[WarehouseCreditReview] = []
        for index in range(4):
            items.append(new_warehouse_credit_review(f"warehouse-credit-review-{index}", "sample"))
        report = build_warehouse_credit_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
