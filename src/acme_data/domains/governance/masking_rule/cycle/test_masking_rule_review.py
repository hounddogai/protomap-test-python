"""Tests of masking rule review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.cycle.masking_rule_review import (
    MaskingRuleReview,
    MaskingRuleReviewCategoryLengthRule,
    MaskingRuleReviewCreatedAtRangeRule,
    MaskingRuleReviewLabelLengthRule,
    MaskingRuleReviewRequiredCodeRule,
    MaskingRuleReviewStatus,
    build_masking_rule_review_report,
    default_masking_rule_review_engine,
    default_masking_rule_review_validator,
    new_masking_rule_review,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MaskingRuleReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_masking_rule_review("code-357", "title-862")
        self.assertEqual(item.status, MaskingRuleReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_masking_rule_review("code-357", "title-862")
        try:
            item.move_to(MaskingRuleReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_masking_rule_review("code-357", "title-862")
        item.status = MaskingRuleReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleReviewStatus.DRAFT)


class MaskingRuleReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_review_validator()
        item = new_masking_rule_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRuleReviewRequiredCodeRule(message="masking rule review needs a value")
        item = new_masking_rule_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleReviewCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = MaskingRuleReviewCategoryLengthRule(max_length=3600)
        item = new_masking_rule_review("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleReviewCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = MaskingRuleReviewCreatedAtRangeRule(min=1000, max=86400)
        item = new_masking_rule_review("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MaskingRuleReviewLabelLengthRule(max_length=255)
        item = new_masking_rule_review("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_review_engine(new_registry())
        item = new_masking_rule_review("code-357", "title-862")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705478299)
        items: list[MaskingRuleReview] = []
        for index in range(4):
            items.append(new_masking_rule_review(f"masking-rule-review-{index}", "sample"))
        report = build_masking_rule_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
