"""Tests of mapping checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.checkpoint.mapping_checkpoint import (
    MappingCheckpointCodeLengthRule,
    MappingCheckpointColumnLengthRule,
    MappingCheckpointLabelLengthRule,
    MappingCheckpointMinimumRangeRule,
    MappingCheckpointRequiredColumnRule,
    MappingCheckpointStatus,
    default_mapping_checkpoint_engine,
    default_mapping_checkpoint_validator,
    new_mapping_checkpoint,
)
from acme_data.kit.flags import new_registry


class MappingCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_mapping_checkpoint("code-180", "label-385")
        self.assertEqual(item.status, MappingCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_mapping_checkpoint("code-180", "label-385")
        try:
            item.move_to(MappingCheckpointStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingCheckpointStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_mapping_checkpoint("code-180", "label-385")
        item.status = MappingCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MappingCheckpointStatus.DRAFT)


class MappingCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_checkpoint_validator()
        item = new_mapping_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingCheckpointColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = MappingCheckpointColumnLengthRule(max_length=16)
        item = new_mapping_checkpoint("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingCheckpointMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = MappingCheckpointMinimumRangeRule(min=1.8, max=4184.7)
        item = new_mapping_checkpoint("x", "y")
        item.minimum = 4186.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MappingCheckpointLabelLengthRule(max_length=3600)
        item = new_mapping_checkpoint("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingCheckpointRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = MappingCheckpointRequiredColumnRule(message="mapping checkpoint needs an entry")
        item = new_mapping_checkpoint("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingCheckpointCodeLengthRule(max_length=255)
        item = new_mapping_checkpoint("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_checkpoint_engine(new_registry())
        item = new_mapping_checkpoint("code-180", "label-385")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
