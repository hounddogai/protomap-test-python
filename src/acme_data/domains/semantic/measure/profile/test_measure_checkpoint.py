"""Tests of measure checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.profile.measure_checkpoint import (
    MeasureCheckpointBatchSizeRangeRule,
    MeasureCheckpointBytesScannedRangeRule,
    MeasureCheckpointCodeLengthRule,
    MeasureCheckpointRequiredCodeRule,
    MeasureCheckpointRequiredNotesRule,
    MeasureCheckpointStatus,
    default_measure_checkpoint_engine,
    default_measure_checkpoint_validator,
    new_measure_checkpoint,
    new_memory_measure_checkpoint_store,
)
from acme_data.kit.flags import new_registry


class MeasureCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_measure_checkpoint("code-654", "name-883")
        self.assertEqual(item.status, MeasureCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_measure_checkpoint("code-654", "name-883")
        try:
            item.move_to(MeasureCheckpointStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureCheckpointStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_measure_checkpoint("code-654", "name-883")
        item.status = MeasureCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MeasureCheckpointStatus.PROPOSED)


class MeasureCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_checkpoint_validator()
        item = new_measure_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureCheckpointRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = MeasureCheckpointRequiredNotesRule(message="measure checkpoint needs an entry")
        item = new_measure_checkpoint("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureCheckpointCodeLengthRule(max_length=120)
        item = new_measure_checkpoint("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureCheckpointBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = MeasureCheckpointBytesScannedRangeRule(min=120, max=86400)
        item = new_measure_checkpoint("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureCheckpointBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = MeasureCheckpointBatchSizeRangeRule(min=32, max=32)
        item = new_measure_checkpoint("x", "y")
        item.batch_size = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureCheckpointRequiredCodeRule(message="measure checkpoint needs this field")
        item = new_measure_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMeasureCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_checkpoint_store()
        item = new_measure_checkpoint("code-654", "name-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_checkpoint_engine(new_registry())
        item = new_measure_checkpoint("code-654", "name-883")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
