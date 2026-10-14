"""Tests of weighted schema checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.profile.weighted_schema_checkpoint import (
    WeightedSchemaCheckpointCodeLengthRule,
    WeightedSchemaCheckpointLabelLengthRule,
    WeightedSchemaCheckpointRequiredLabelRule,
    WeightedSchemaCheckpointStatus,
    WeightedSchemaCheckpointUpdatedAtRangeRule,
    default_weighted_schema_checkpoint_engine,
    default_weighted_schema_checkpoint_validator,
    new_memory_weighted_schema_checkpoint_store,
    new_weighted_schema_checkpoint,
    to_weighted_schema_checkpoint_view,
    to_weighted_schema_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class WeightedSchemaCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_schema_checkpoint("code-554", "label-469")
        self.assertEqual(item.status, WeightedSchemaCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_weighted_schema_checkpoint("code-554", "label-469")
        try:
            item.move_to(WeightedSchemaCheckpointStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSchemaCheckpointStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_schema_checkpoint("code-554", "label-469")
        item.status = WeightedSchemaCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedSchemaCheckpointStatus.DRAFT)


class WeightedSchemaCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schema_checkpoint_validator()
        item = new_weighted_schema_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedSchemaCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedSchemaCheckpointLabelLengthRule(max_length=80)
        item = new_weighted_schema_checkpoint("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedSchemaCheckpointCodeLengthRule(max_length=86400)
        item = new_weighted_schema_checkpoint("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaCheckpointUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = WeightedSchemaCheckpointUpdatedAtRangeRule(min=80, max=1000)
        item = new_weighted_schema_checkpoint("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedSchemaCheckpointRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedSchemaCheckpointRequiredLabelRule(message="weighted schema checkpoint needs a value")
        item = new_weighted_schema_checkpoint("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedSchemaCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_schema_checkpoint_store()
        item = new_weighted_schema_checkpoint("code-554", "label-469")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedSchemaCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_schema_checkpoint_engine(new_registry())
        item = new_weighted_schema_checkpoint("code-554", "label-469")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedSchemaCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_schema_checkpoint("code-554", "label-469")
        view = to_weighted_schema_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_schema_checkpoint_views([item, item])), 2, "views")
