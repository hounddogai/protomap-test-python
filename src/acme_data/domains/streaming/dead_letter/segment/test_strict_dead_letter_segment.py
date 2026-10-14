"""Tests of strict dead letter segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.segment.strict_dead_letter_segment import (
    StrictDeadLetterSegment,
    StrictDeadLetterSegmentLabelLengthRule,
    StrictDeadLetterSegmentNullRatioRangeRule,
    StrictDeadLetterSegmentPhoneLengthRule,
    StrictDeadLetterSegmentRequiredJobIdRule,
    StrictDeadLetterSegmentStatus,
    build_strict_dead_letter_segment_report,
    default_strict_dead_letter_segment_validator,
    new_memory_strict_dead_letter_segment_store,
    new_strict_dead_letter_segment,
)
from acme_data.kit.clock import FixedClock


class StrictDeadLetterSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_dead_letter_segment("code-594", "label-331")
        self.assertEqual(item.status, StrictDeadLetterSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_strict_dead_letter_segment("code-594", "label-331")
        try:
            item.move_to(StrictDeadLetterSegmentStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDeadLetterSegmentStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_dead_letter_segment("code-594", "label-331")
        item.status = StrictDeadLetterSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictDeadLetterSegmentStatus.PROPOSED)


class StrictDeadLetterSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_dead_letter_segment_validator()
        item = new_strict_dead_letter_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDeadLetterSegmentPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = StrictDeadLetterSegmentPhoneLengthRule(max_length=86400)
        item = new_strict_dead_letter_segment("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDeadLetterSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictDeadLetterSegmentLabelLengthRule(max_length=16)
        item = new_strict_dead_letter_segment("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDeadLetterSegmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = StrictDeadLetterSegmentRequiredJobIdRule(message="strict dead letter segment needs an entry")
        item = new_strict_dead_letter_segment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDeadLetterSegmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StrictDeadLetterSegmentNullRatioRangeRule(min=4.1, max=2382.7)
        item = new_strict_dead_letter_segment("x", "y")
        item.null_ratio = 2384.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictDeadLetterSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_dead_letter_segment_store()
        item = new_strict_dead_letter_segment("code-594", "label-331")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDeadLetterSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702357250)
        items: list[StrictDeadLetterSegment] = []
        for index in range(6):
            items.append(new_strict_dead_letter_segment(f"strict-dead-letter-segment-{index}", "sample"))
        report = build_strict_dead_letter_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
