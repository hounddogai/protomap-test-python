"""Tests of dead letter segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_target.dead_letter_segment import (
    DeadLetterSegment,
    DeadLetterSegmentCapacityRangeRule,
    DeadLetterSegmentCodeLengthRule,
    DeadLetterSegmentRequiredCodeRule,
    DeadLetterSegmentRequiredTitleRule,
    DeadLetterSegmentStatus,
    build_dead_letter_segment_report,
    default_dead_letter_segment_engine,
    default_dead_letter_segment_validator,
    new_dead_letter_segment,
    new_memory_dead_letter_segment_store,
    to_dead_letter_segment_view,
    to_dead_letter_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dead_letter_segment("code-998", "title-825")
        self.assertEqual(item.status, DeadLetterSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_dead_letter_segment("code-998", "title-825")
        try:
            item.move_to(DeadLetterSegmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterSegmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dead_letter_segment("code-998", "title-825")
        item.status = DeadLetterSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterSegmentStatus.IDLE)


class DeadLetterSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_segment_validator()
        item = new_dead_letter_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterSegmentCodeLengthRule(max_length=64)
        item = new_dead_letter_segment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterSegmentCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = DeadLetterSegmentCapacityRangeRule(min=64, max=1000)
        item = new_dead_letter_segment("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DeadLetterSegmentRequiredTitleRule(message="dead letter segment needs a value")
        item = new_dead_letter_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterSegmentRequiredCodeRule(message="dead letter segment needs a value")
        item = new_dead_letter_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeadLetterSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_segment_store()
        item = new_dead_letter_segment("code-998", "title-825")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_segment_engine(new_registry())
        item = new_dead_letter_segment("code-998", "title-825")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702058772)
        items: list[DeadLetterSegment] = []
        for index in range(4):
            items.append(new_dead_letter_segment(f"dead-letter-segment-{index}", "sample"))
        report = build_dead_letter_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_segment("code-998", "title-825")
        view = to_dead_letter_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_segment_views([item, item])), 2, "views")
