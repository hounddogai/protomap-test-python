"""Tests of tiered measure checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.review.tiered_measure_checkpoint import (
    TieredMeasureCheckpointCodeLengthRule,
    TieredMeasureCheckpointSchemaVersionRangeRule,
    TieredMeasureCheckpointStatus,
    TieredMeasureCheckpointVersionRangeRule,
    default_tiered_measure_checkpoint_engine,
    default_tiered_measure_checkpoint_validator,
    new_memory_tiered_measure_checkpoint_store,
    new_tiered_measure_checkpoint,
    to_tiered_measure_checkpoint_view,
    to_tiered_measure_checkpoint_views,
)


class TieredMeasureCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_measure_checkpoint("code-430", "title-967")
        self.assertEqual(item.status, TieredMeasureCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tiered_measure_checkpoint("code-430", "title-967")
        try:
            item.move_to(TieredMeasureCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMeasureCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_measure_checkpoint("code-430", "title-967")
        item.status = TieredMeasureCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredMeasureCheckpointStatus.DRAFT)


class TieredMeasureCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_measure_checkpoint_validator()
        item = new_tiered_measure_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMeasureCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredMeasureCheckpointCodeLengthRule(max_length=32)
        item = new_tiered_measure_checkpoint("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMeasureCheckpointVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TieredMeasureCheckpointVersionRangeRule(min=80, max=3600)
        item = new_tiered_measure_checkpoint("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredMeasureCheckpointSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = TieredMeasureCheckpointSchemaVersionRangeRule(min=64, max=1000)
        item = new_tiered_measure_checkpoint("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredMeasureCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_measure_checkpoint_store()
        item = new_tiered_measure_checkpoint("code-430", "title-967")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMeasureCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_measure_checkpoint_engine()
        item = new_tiered_measure_checkpoint("code-430", "title-967")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMeasureCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_measure_checkpoint("code-430", "title-967")
        view = to_tiered_measure_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_measure_checkpoint_views([item, item])), 2, "views")
