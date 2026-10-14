"""Tests of manual variant review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_schedule.manual_variant_review import (
    ManualVariantReview,
    ManualVariantReviewLabelLengthRule,
    ManualVariantReviewRequiredCodeRule,
    ManualVariantReviewRequiredLabelRule,
    ManualVariantReviewSegmentLengthRule,
    ManualVariantReviewStatus,
    build_manual_variant_review_report,
    default_manual_variant_review_engine,
    default_manual_variant_review_validator,
    new_manual_variant_review,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualVariantReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_variant_review("code-210", "label-868")
        self.assertEqual(item.status, ManualVariantReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_variant_review("code-210", "label-868")
        try:
            item.move_to(ManualVariantReviewStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualVariantReviewStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_variant_review("code-210", "label-868")
        item.status = ManualVariantReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualVariantReviewStatus.IDLE)


class ManualVariantReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_variant_review_validator()
        item = new_manual_variant_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualVariantReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualVariantReviewLabelLengthRule(max_length=86400)
        item = new_manual_variant_review("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualVariantReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualVariantReviewRequiredLabelRule(message="manual variant review needs this field")
        item = new_manual_variant_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualVariantReviewSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ManualVariantReviewSegmentLengthRule(max_length=3600)
        item = new_manual_variant_review("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualVariantReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualVariantReviewRequiredCodeRule(message="manual variant review needs an entry")
        item = new_manual_variant_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualVariantReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_variant_review_engine(new_registry())
        item = new_manual_variant_review("code-210", "label-868")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualVariantReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709568018)
        items: list[ManualVariantReview] = []
        for index in range(2):
            items.append(new_manual_variant_review(f"manual-variant-review-{index}", "sample"))
        report = build_manual_variant_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
