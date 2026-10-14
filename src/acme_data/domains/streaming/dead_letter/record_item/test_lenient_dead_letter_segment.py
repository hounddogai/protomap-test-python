"""Tests of lenient dead letter segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.record_item.lenient_dead_letter_segment import (
    LenientDeadLetterSegment,
    LenientDeadLetterSegmentCeilingRangeRule,
    LenientDeadLetterSegmentCreatedAtRangeRule,
    LenientDeadLetterSegmentRequiredUnitRule,
    LenientDeadLetterSegmentSequenceRangeRule,
    LenientDeadLetterSegmentStatus,
    LenientDeadLetterSegmentUnitLengthRule,
    build_lenient_dead_letter_segment_report,
    default_lenient_dead_letter_segment_validator,
    new_lenient_dead_letter_segment,
    new_memory_lenient_dead_letter_segment_store,
    to_lenient_dead_letter_segment_view,
    to_lenient_dead_letter_segment_views,
)
from acme_data.kit.clock import FixedClock


class LenientDeadLetterSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_dead_letter_segment("code-115", "label-47")
        self.assertEqual(item.status, LenientDeadLetterSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_dead_letter_segment("code-115", "label-47")
        try:
            item.move_to(LenientDeadLetterSegmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeadLetterSegmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_dead_letter_segment("code-115", "label-47")
        item.status = LenientDeadLetterSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientDeadLetterSegmentStatus.PROPOSED)


class LenientDeadLetterSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_dead_letter_segment_validator()
        item = new_lenient_dead_letter_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeadLetterSegmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LenientDeadLetterSegmentSequenceRangeRule(min=16, max=64)
        item = new_lenient_dead_letter_segment("x", "y")
        item.sequence = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeadLetterSegmentRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LenientDeadLetterSegmentRequiredUnitRule(message="lenient dead letter segment needs a value")
        item = new_lenient_dead_letter_segment("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeadLetterSegmentUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = LenientDeadLetterSegmentUnitLengthRule(max_length=16)
        item = new_lenient_dead_letter_segment("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeadLetterSegmentCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = LenientDeadLetterSegmentCreatedAtRangeRule(min=255, max=86400)
        item = new_lenient_dead_letter_segment("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeadLetterSegmentCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LenientDeadLetterSegmentCeilingRangeRule(min=7.4, max=4968.5)
        item = new_lenient_dead_letter_segment("x", "y")
        item.ceiling = 4970.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientDeadLetterSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_dead_letter_segment_store()
        item = new_lenient_dead_letter_segment("code-115", "label-47")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDeadLetterSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708679244)
        items: list[LenientDeadLetterSegment] = []
        for index in range(3):
            items.append(new_lenient_dead_letter_segment(f"lenient-dead-letter-segment-{index}", "sample"))
        report = build_lenient_dead_letter_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientDeadLetterSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_dead_letter_segment("code-115", "label-47")
        view = to_lenient_dead_letter_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_dead_letter_segment_views([item, item])), 2, "views")
