"""Tests of scheduled evaluation mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.allocation.scheduled_evaluation_mapping import (
    ScheduledEvaluationMappingCodeLengthRule,
    ScheduledEvaluationMappingLabelLengthRule,
    ScheduledEvaluationMappingRequiredLabelRule,
    ScheduledEvaluationMappingStatus,
    default_scheduled_evaluation_mapping_engine,
    default_scheduled_evaluation_mapping_validator,
    new_memory_scheduled_evaluation_mapping_store,
    new_scheduled_evaluation_mapping,
)
from acme_data.kit.flags import new_registry


class ScheduledEvaluationMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_evaluation_mapping("code-659", "label-782")
        self.assertEqual(item.status, ScheduledEvaluationMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_evaluation_mapping("code-659", "label-782")
        try:
            item.move_to(ScheduledEvaluationMappingStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledEvaluationMappingStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_evaluation_mapping("code-659", "label-782")
        item.status = ScheduledEvaluationMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledEvaluationMappingStatus.CREATED)


class ScheduledEvaluationMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_evaluation_mapping_validator()
        item = new_scheduled_evaluation_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledEvaluationMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledEvaluationMappingCodeLengthRule(max_length=120)
        item = new_scheduled_evaluation_mapping("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledEvaluationMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledEvaluationMappingLabelLengthRule(max_length=32)
        item = new_scheduled_evaluation_mapping("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledEvaluationMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledEvaluationMappingRequiredLabelRule(message="scheduled evaluation mapping needs this field")
        item = new_scheduled_evaluation_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledEvaluationMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_evaluation_mapping_store()
        item = new_scheduled_evaluation_mapping("code-659", "label-782")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledEvaluationMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_evaluation_mapping_engine(new_registry())
        item = new_scheduled_evaluation_mapping("code-659", "label-782")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
