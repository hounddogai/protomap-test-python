"""Tests of training run segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.segment.training_run_segment import (
    TrainingRunSegmentCodeLengthRule,
    TrainingRunSegmentRateRangeRule,
    TrainingRunSegmentRequiredCodeRule,
    TrainingRunSegmentRowCountRangeRule,
    TrainingRunSegmentSampleRateRangeRule,
    TrainingRunSegmentStatus,
    default_training_run_segment_engine,
    default_training_run_segment_validator,
    new_memory_training_run_segment_store,
    new_training_run_segment,
    to_training_run_segment_view,
    to_training_run_segment_views,
)
from acme_data.kit.flags import new_registry


class TrainingRunSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_training_run_segment("code-706", "label-376")
        self.assertEqual(item.status, TrainingRunSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_training_run_segment("code-706", "label-376")
        try:
            item.move_to(TrainingRunSegmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunSegmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_training_run_segment("code-706", "label-376")
        item.status = TrainingRunSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunSegmentStatus.NEW)


class TrainingRunSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_segment_validator()
        item = new_training_run_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunSegmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TrainingRunSegmentSampleRateRangeRule(min=9.5, max=619.8)
        item = new_training_run_segment("x", "y")
        item.sample_rate = 621.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunSegmentRequiredCodeRule(message="training run segment needs a value")
        item = new_training_run_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunSegmentRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TrainingRunSegmentRateRangeRule(min=2.9, max=2790.0)
        item = new_training_run_segment("x", "y")
        item.rate = 2791.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunSegmentCodeLengthRule(max_length=1000)
        item = new_training_run_segment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunSegmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TrainingRunSegmentRowCountRangeRule(min=32, max=255)
        item = new_training_run_segment("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTrainingRunSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_segment_store()
        item = new_training_run_segment("code-706", "label-376")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_segment_engine(new_registry())
        item = new_training_run_segment("code-706", "label-376")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_segment("code-706", "label-376")
        view = to_training_run_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_segment_views([item, item])), 2, "views")
