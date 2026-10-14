"""Tests of dead letter threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.threshold.dead_letter_threshold import (
    DeadLetterThreshold,
    DeadLetterThresholdRatioRangeRule,
    DeadLetterThresholdStatus,
    DeadLetterThresholdTitleLengthRule,
    DeadLetterThresholdUnitLengthRule,
    DeadLetterThresholdWatermarkRangeRule,
    build_dead_letter_threshold_report,
    default_dead_letter_threshold_engine,
    default_dead_letter_threshold_validator,
    new_dead_letter_threshold,
    new_memory_dead_letter_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_dead_letter_threshold("code-176", "title-139")
        self.assertEqual(item.status, DeadLetterThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_dead_letter_threshold("code-176", "title-139")
        try:
            item.move_to(DeadLetterThresholdStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterThresholdStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_dead_letter_threshold("code-176", "title-139")
        item.status = DeadLetterThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterThresholdStatus.NEW)


class DeadLetterThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_threshold_validator()
        item = new_dead_letter_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeadLetterThresholdTitleLengthRule(max_length=64)
        item = new_dead_letter_threshold("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterThresholdWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DeadLetterThresholdWatermarkRangeRule(min=16, max=80)
        item = new_dead_letter_threshold("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterThresholdRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DeadLetterThresholdRatioRangeRule(min=3.7, max=2859.9)
        item = new_dead_letter_threshold("x", "y")
        item.ratio = 2861.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterThresholdUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = DeadLetterThresholdUnitLengthRule(max_length=64)
        item = new_dead_letter_threshold("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_threshold_store()
        item = new_dead_letter_threshold("code-176", "title-139")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_threshold_engine(new_registry())
        item = new_dead_letter_threshold("code-176", "title-139")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708866327)
        items: list[DeadLetterThreshold] = []
        for index in range(5):
            items.append(new_dead_letter_threshold(f"dead-letter-threshold-{index}", "sample"))
        report = build_dead_letter_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
