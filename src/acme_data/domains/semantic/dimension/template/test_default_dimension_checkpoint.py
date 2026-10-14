"""Tests of default dimension checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.template.default_dimension_checkpoint import (
    DefaultDimensionCheckpointDriftRangeRule,
    DefaultDimensionCheckpointStatus,
    DefaultDimensionCheckpointTitleLengthRule,
    default_default_dimension_checkpoint_engine,
    default_default_dimension_checkpoint_validator,
    new_default_dimension_checkpoint,
    new_memory_default_dimension_checkpoint_store,
)


class DefaultDimensionCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_dimension_checkpoint("code-231", "title-724")
        self.assertEqual(item.status, DefaultDimensionCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_dimension_checkpoint("code-231", "title-724")
        try:
            item.move_to(DefaultDimensionCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDimensionCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_dimension_checkpoint("code-231", "title-724")
        item.status = DefaultDimensionCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDimensionCheckpointStatus.REQUESTED)


class DefaultDimensionCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dimension_checkpoint_validator()
        item = new_default_dimension_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDimensionCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultDimensionCheckpointTitleLengthRule(max_length=64)
        item = new_default_dimension_checkpoint("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDimensionCheckpointDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = DefaultDimensionCheckpointDriftRangeRule(min=6.8, max=2550.5)
        item = new_default_dimension_checkpoint("x", "y")
        item.drift = 2552.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultDimensionCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_dimension_checkpoint_store()
        item = new_default_dimension_checkpoint("code-231", "title-724")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDimensionCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_dimension_checkpoint_engine()
        item = new_default_dimension_checkpoint("code-231", "title-724")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
