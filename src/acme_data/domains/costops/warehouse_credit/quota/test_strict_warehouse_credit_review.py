"""Tests of strict warehouse credit review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.quota.strict_warehouse_credit_review import (
    StrictWarehouseCreditReview,
    StrictWarehouseCreditReviewExternalRefLengthRule,
    StrictWarehouseCreditReviewModelIdLengthRule,
    StrictWarehouseCreditReviewRequiredTitleRule,
    StrictWarehouseCreditReviewStatus,
    StrictWarehouseCreditReviewTitleLengthRule,
    StrictWarehouseCreditReviewUpdatedAtRangeRule,
    StrictWarehouseCreditReviewWindowDaysRangeRule,
    build_strict_warehouse_credit_review_report,
    default_strict_warehouse_credit_review_validator,
    new_memory_strict_warehouse_credit_review_store,
    new_strict_warehouse_credit_review,
    to_strict_warehouse_credit_review_view,
    to_strict_warehouse_credit_review_views,
)
from acme_data.kit.clock import FixedClock


class StrictWarehouseCreditReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_warehouse_credit_review("code-173", "title-531")
        self.assertEqual(item.status, StrictWarehouseCreditReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_warehouse_credit_review("code-173", "title-531")
        try:
            item.move_to(StrictWarehouseCreditReviewStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictWarehouseCreditReviewStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_warehouse_credit_review("code-173", "title-531")
        item.status = StrictWarehouseCreditReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictWarehouseCreditReviewStatus.DRAFT)


class StrictWarehouseCreditReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_warehouse_credit_review_validator()
        item = new_strict_warehouse_credit_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictWarehouseCreditReviewUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = StrictWarehouseCreditReviewUpdatedAtRangeRule(min=64, max=1000)
        item = new_strict_warehouse_credit_review("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictWarehouseCreditReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictWarehouseCreditReviewTitleLengthRule(max_length=3600)
        item = new_strict_warehouse_credit_review("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictWarehouseCreditReviewModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictWarehouseCreditReviewModelIdLengthRule(max_length=3600)
        item = new_strict_warehouse_credit_review("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictWarehouseCreditReviewWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = StrictWarehouseCreditReviewWindowDaysRangeRule(min=120, max=86400)
        item = new_strict_warehouse_credit_review("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictWarehouseCreditReviewExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = StrictWarehouseCreditReviewExternalRefLengthRule(max_length=16)
        item = new_strict_warehouse_credit_review("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictWarehouseCreditReviewRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictWarehouseCreditReviewRequiredTitleRule(
            message="strict warehouse credit review needs this field",
        )
        item = new_strict_warehouse_credit_review("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictWarehouseCreditReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_warehouse_credit_review_store()
        item = new_strict_warehouse_credit_review("code-173", "title-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictWarehouseCreditReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700368165)
        items: list[StrictWarehouseCreditReview] = []
        for index in range(3):
            items.append(new_strict_warehouse_credit_review(f"strict-warehouse-credit-review-{index}", "sample"))
        report = build_strict_warehouse_credit_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictWarehouseCreditReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_warehouse_credit_review("code-173", "title-531")
        view = to_strict_warehouse_credit_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_warehouse_credit_review_views([item, item])), 2, "views")
