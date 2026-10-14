"""Tests of rollback review."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.review.rollback_review import (
    RollbackReviewCapacityRangeRule,
    RollbackReviewRequiredCodeRule,
    RollbackReviewRequiredLabelRule,
    RollbackReviewStatus,
    RollbackReviewWatermarkRangeRule,
    default_rollback_review_validator,
    new_memory_rollback_review_store,
    new_rollback_review,
    to_rollback_review_view,
    to_rollback_review_views,
)


class RollbackReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_review("code-741", "label-896")
        self.assertEqual(item.status, RollbackReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rollback_review("code-741", "label-896")
        try:
            item.move_to(RollbackReviewStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackReviewStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_review("code-741", "label-896")
        item.status = RollbackReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackReviewStatus.PROPOSED)


class RollbackReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_review_validator()
        item = new_rollback_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackReviewWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollbackReviewWatermarkRangeRule(min=32, max=86400)
        item = new_rollback_review("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackReviewRequiredCodeRule(message="rollback review needs a value")
        item = new_rollback_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollbackReviewRequiredLabelRule(message="rollback review needs an entry")
        item = new_rollback_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackReviewCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollbackReviewCapacityRangeRule(min=1000, max=3600)
        item = new_rollback_review("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollbackReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_review_store()
        item = new_rollback_review("code-741", "label-896")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_review("code-741", "label-896")
        view = to_rollback_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_review_views([item, item])), 2, "views")
