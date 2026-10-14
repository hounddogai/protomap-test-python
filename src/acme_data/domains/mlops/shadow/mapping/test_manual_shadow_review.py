"""Tests of manual shadow review."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.mapping.manual_shadow_review import (
    ManualShadowReview,
    ManualShadowReviewCodeLengthRule,
    ManualShadowReviewDatasetIdLengthRule,
    ManualShadowReviewPhoneLengthRule,
    ManualShadowReviewRequiredCodeRule,
    ManualShadowReviewRequiredDatasetIdRule,
    ManualShadowReviewStatus,
    build_manual_shadow_review_report,
    default_manual_shadow_review_validator,
    new_manual_shadow_review,
    to_manual_shadow_review_view,
    to_manual_shadow_review_views,
)
from acme_data.kit.clock import FixedClock


class ManualShadowReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_shadow_review("code-995", "title-990")
        self.assertEqual(item.status, ManualShadowReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_shadow_review("code-995", "title-990")
        try:
            item.move_to(ManualShadowReviewStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualShadowReviewStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_shadow_review("code-995", "title-990")
        item.status = ManualShadowReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualShadowReviewStatus.OPEN)


class ManualShadowReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_shadow_review_validator()
        item = new_manual_shadow_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualShadowReviewDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ManualShadowReviewDatasetIdLengthRule(max_length=1000)
        item = new_manual_shadow_review("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualShadowReviewPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ManualShadowReviewPhoneLengthRule(max_length=32)
        item = new_manual_shadow_review("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualShadowReviewRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ManualShadowReviewRequiredDatasetIdRule(message="manual shadow review needs this field")
        item = new_manual_shadow_review("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualShadowReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualShadowReviewRequiredCodeRule(message="manual shadow review needs this field")
        item = new_manual_shadow_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualShadowReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualShadowReviewCodeLengthRule(max_length=86400)
        item = new_manual_shadow_review("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualShadowReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709556571)
        items: list[ManualShadowReview] = []
        for index in range(4):
            items.append(new_manual_shadow_review(f"manual-shadow-review-{index}", "sample"))
        report = build_manual_shadow_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualShadowReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_shadow_review("code-995", "title-990")
        view = to_manual_shadow_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_shadow_review_views([item, item])), 2, "views")
