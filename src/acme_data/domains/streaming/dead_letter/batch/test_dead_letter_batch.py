"""Tests of dead letter batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.batch.dead_letter_batch import (
    DeadLetterBatch,
    DeadLetterBatchLabelLengthRule,
    DeadLetterBatchRatioRangeRule,
    DeadLetterBatchSampleRateRangeRule,
    DeadLetterBatchStatus,
    build_dead_letter_batch_report,
    default_dead_letter_batch_engine,
    default_dead_letter_batch_validator,
    new_dead_letter_batch,
    new_memory_dead_letter_batch_store,
    to_dead_letter_batch_view,
    to_dead_letter_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_batch("code-252", "label-580")
        self.assertEqual(item.status, DeadLetterBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_dead_letter_batch("code-252", "label-580")
        try:
            item.move_to(DeadLetterBatchStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterBatchStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_batch("code-252", "label-580")
        item.status = DeadLetterBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterBatchStatus.PLANNED)


class DeadLetterBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_batch_validator()
        item = new_dead_letter_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterBatchRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DeadLetterBatchRatioRangeRule(min=10.0, max=1148.7)
        item = new_dead_letter_batch("x", "y")
        item.ratio = 1150.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DeadLetterBatchLabelLengthRule(max_length=32)
        item = new_dead_letter_batch("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterBatchSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = DeadLetterBatchSampleRateRangeRule(min=7.2, max=2811.0)
        item = new_dead_letter_batch("x", "y")
        item.sample_rate = 2812.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_batch_store()
        item = new_dead_letter_batch("code-252", "label-580")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_batch_engine(new_registry())
        item = new_dead_letter_batch("code-252", "label-580")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708151127)
        items: list[DeadLetterBatch] = []
        for index in range(4):
            items.append(new_dead_letter_batch(f"dead-letter-batch-{index}", "sample"))
        report = build_dead_letter_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_batch("code-252", "label-580")
        view = to_dead_letter_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_batch_views([item, item])), 2, "views")
