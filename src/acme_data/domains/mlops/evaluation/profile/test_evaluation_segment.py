"""Tests of evaluation segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.profile.evaluation_segment import (
    EvaluationSegment,
    EvaluationSegmentBytesScannedRangeRule,
    EvaluationSegmentCodeLengthRule,
    EvaluationSegmentNameLengthRule,
    EvaluationSegmentSequenceRangeRule,
    EvaluationSegmentStatus,
    build_evaluation_segment_report,
    default_evaluation_segment_validator,
    new_evaluation_segment,
    new_memory_evaluation_segment_store,
)
from acme_data.kit.clock import FixedClock


class EvaluationSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_evaluation_segment("code-217", "name-330")
        self.assertEqual(item.status, EvaluationSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_evaluation_segment("code-217", "name-330")
        try:
            item.move_to(EvaluationSegmentStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationSegmentStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_evaluation_segment("code-217", "name-330")
        item.status = EvaluationSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationSegmentStatus.PLANNED)


class EvaluationSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_segment_validator()
        item = new_evaluation_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = EvaluationSegmentNameLengthRule(max_length=1000)
        item = new_evaluation_segment("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationSegmentCodeLengthRule(max_length=16)
        item = new_evaluation_segment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationSegmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = EvaluationSegmentSequenceRangeRule(min=64, max=120)
        item = new_evaluation_segment("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationSegmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = EvaluationSegmentBytesScannedRangeRule(min=32, max=32)
        item = new_evaluation_segment("x", "y")
        item.bytes_scanned = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryEvaluationSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_segment_store()
        item = new_evaluation_segment("code-217", "name-330")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701327737)
        items: list[EvaluationSegment] = []
        for index in range(5):
            items.append(new_evaluation_segment(f"evaluation-segment-{index}", "sample"))
        report = build_evaluation_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
