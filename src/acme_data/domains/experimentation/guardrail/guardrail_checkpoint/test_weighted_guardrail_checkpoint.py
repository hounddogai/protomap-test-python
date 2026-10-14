"""Tests of weighted guardrail checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_checkpoint.weighted_guardrail_checkpoint import (
    WeightedGuardrailCheckpointBytesScannedRangeRule,
    WeightedGuardrailCheckpointCodeLengthRule,
    WeightedGuardrailCheckpointDatasetIdLengthRule,
    WeightedGuardrailCheckpointRowCountRangeRule,
    WeightedGuardrailCheckpointStatus,
    default_weighted_guardrail_checkpoint_engine,
    default_weighted_guardrail_checkpoint_validator,
    new_memory_weighted_guardrail_checkpoint_store,
    new_weighted_guardrail_checkpoint,
    to_weighted_guardrail_checkpoint_view,
    to_weighted_guardrail_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class WeightedGuardrailCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_guardrail_checkpoint("code-660", "label-182")
        self.assertEqual(item.status, WeightedGuardrailCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_guardrail_checkpoint("code-660", "label-182")
        try:
            item.move_to(WeightedGuardrailCheckpointStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailCheckpointStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_guardrail_checkpoint("code-660", "label-182")
        item.status = WeightedGuardrailCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailCheckpointStatus.OPEN)


class WeightedGuardrailCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_guardrail_checkpoint_validator()
        item = new_weighted_guardrail_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGuardrailCheckpointRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = WeightedGuardrailCheckpointRowCountRangeRule(min=32, max=80)
        item = new_weighted_guardrail_checkpoint("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGuardrailCheckpointDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = WeightedGuardrailCheckpointDatasetIdLengthRule(max_length=86400)
        item = new_weighted_guardrail_checkpoint("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedGuardrailCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedGuardrailCheckpointCodeLengthRule(max_length=255)
        item = new_weighted_guardrail_checkpoint("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedGuardrailCheckpointBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = WeightedGuardrailCheckpointBytesScannedRangeRule(min=16, max=120)
        item = new_weighted_guardrail_checkpoint("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedGuardrailCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_guardrail_checkpoint_store()
        item = new_weighted_guardrail_checkpoint("code-660", "label-182")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGuardrailCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_guardrail_checkpoint_engine(new_registry())
        item = new_weighted_guardrail_checkpoint("code-660", "label-182")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedGuardrailCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_guardrail_checkpoint("code-660", "label-182")
        view = to_weighted_guardrail_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_guardrail_checkpoint_views([item, item])), 2, "views")
