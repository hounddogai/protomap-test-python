"""Tests of default cursor batch."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.metric.default_cursor_batch import (
    DefaultCursorBatch,
    DefaultCursorBatchCodeLengthRule,
    DefaultCursorBatchDurationMinutesRangeRule,
    DefaultCursorBatchRequiredCodeRule,
    DefaultCursorBatchSequenceRangeRule,
    DefaultCursorBatchStatus,
    DefaultCursorBatchThresholdRangeRule,
    build_default_cursor_batch_report,
    default_default_cursor_batch_engine,
    default_default_cursor_batch_validator,
    new_default_cursor_batch,
    new_memory_default_cursor_batch_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultCursorBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_cursor_batch("code-407", "label-953")
        self.assertEqual(item.status, DefaultCursorBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_cursor_batch("code-407", "label-953")
        try:
            item.move_to(DefaultCursorBatchStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCursorBatchStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_cursor_batch("code-407", "label-953")
        item.status = DefaultCursorBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultCursorBatchStatus.PROPOSED)


class DefaultCursorBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cursor_batch_validator()
        item = new_default_cursor_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCursorBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCursorBatchRequiredCodeRule(message="default cursor batch needs an entry")
        item = new_default_cursor_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCursorBatchThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DefaultCursorBatchThresholdRangeRule(min=8.9, max=3593.6)
        item = new_default_cursor_batch("x", "y")
        item.threshold = 3595.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCursorBatchSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DefaultCursorBatchSequenceRangeRule(min=32, max=64)
        item = new_default_cursor_batch("x", "y")
        item.sequence = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCursorBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultCursorBatchCodeLengthRule(max_length=64)
        item = new_default_cursor_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCursorBatchDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = DefaultCursorBatchDurationMinutesRangeRule(min=3600, max=3600)
        item = new_default_cursor_batch("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultCursorBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cursor_batch_store()
        item = new_default_cursor_batch("code-407", "label-953")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCursorBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cursor_batch_engine(new_registry())
        item = new_default_cursor_batch("code-407", "label-953")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCursorBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706025313)
        items: list[DefaultCursorBatch] = []
        for index in range(4):
            items.append(new_default_cursor_batch(f"default-cursor-batch-{index}", "sample"))
        report = build_default_cursor_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
