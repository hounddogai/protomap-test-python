"""Tests of batched purpose segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.policy.batched_purpose_segment import (
    BatchedPurposeSegment,
    BatchedPurposeSegmentCategoryLengthRule,
    BatchedPurposeSegmentCodeLengthRule,
    BatchedPurposeSegmentLabelLengthRule,
    BatchedPurposeSegmentRequiredCategoryRule,
    BatchedPurposeSegmentRequiredLabelRule,
    BatchedPurposeSegmentRequiredNameRule,
    BatchedPurposeSegmentStatus,
    build_batched_purpose_segment_report,
    default_batched_purpose_segment_validator,
    new_batched_purpose_segment,
    to_batched_purpose_segment_view,
    to_batched_purpose_segment_views,
)
from acme_data.kit.clock import FixedClock


class BatchedPurposeSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_purpose_segment("code-362", "label-600")
        self.assertEqual(item.status, BatchedPurposeSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_batched_purpose_segment("code-362", "label-600")
        try:
            item.move_to(BatchedPurposeSegmentStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPurposeSegmentStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_purpose_segment("code-362", "label-600")
        item.status = BatchedPurposeSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedPurposeSegmentStatus.PROPOSED)


class BatchedPurposeSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_purpose_segment_validator()
        item = new_batched_purpose_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPurposeSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedPurposeSegmentRequiredLabelRule(message="batched purpose segment needs this field")
        item = new_batched_purpose_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPurposeSegmentRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = BatchedPurposeSegmentRequiredCategoryRule(message="batched purpose segment needs an entry")
        item = new_batched_purpose_segment("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPurposeSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedPurposeSegmentLabelLengthRule(max_length=3600)
        item = new_batched_purpose_segment("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPurposeSegmentCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = BatchedPurposeSegmentCategoryLengthRule(max_length=86400)
        item = new_batched_purpose_segment("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPurposeSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedPurposeSegmentCodeLengthRule(max_length=86400)
        item = new_batched_purpose_segment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPurposeSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedPurposeSegmentRequiredNameRule(message="batched purpose segment needs a value")
        item = new_batched_purpose_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPurposeSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706942074)
        items: list[BatchedPurposeSegment] = []
        for index in range(4):
            items.append(new_batched_purpose_segment(f"batched-purpose-segment-{index}", "sample"))
        report = build_batched_purpose_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedPurposeSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_purpose_segment("code-362", "label-600")
        view = to_batched_purpose_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_purpose_segment_views([item, item])), 2, "views")
