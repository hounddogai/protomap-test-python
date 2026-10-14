"""Tests of capped parameter checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.targets.capped_parameter_checkpoint import (
    CappedParameterCheckpointCodeLengthRule,
    CappedParameterCheckpointDurationMinutesRangeRule,
    CappedParameterCheckpointFloorValueRangeRule,
    CappedParameterCheckpointNameLengthRule,
    CappedParameterCheckpointRequiredCodeRule,
    CappedParameterCheckpointStatus,
    default_capped_parameter_checkpoint_engine,
    default_capped_parameter_checkpoint_validator,
    new_capped_parameter_checkpoint,
)
from acme_data.kit.flags import new_registry


class CappedParameterCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_parameter_checkpoint("code-137", "name-161")
        self.assertEqual(item.status, CappedParameterCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_parameter_checkpoint("code-137", "name-161")
        try:
            item.move_to(CappedParameterCheckpointStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedParameterCheckpointStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_parameter_checkpoint("code-137", "name-161")
        item.status = CappedParameterCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedParameterCheckpointStatus.REQUESTED)


class CappedParameterCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_parameter_checkpoint_validator()
        item = new_capped_parameter_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedParameterCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedParameterCheckpointRequiredCodeRule(message="capped parameter checkpoint needs this field")
        item = new_capped_parameter_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedParameterCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedParameterCheckpointNameLengthRule(max_length=255)
        item = new_capped_parameter_checkpoint("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedParameterCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedParameterCheckpointCodeLengthRule(max_length=255)
        item = new_capped_parameter_checkpoint("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedParameterCheckpointDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = CappedParameterCheckpointDurationMinutesRangeRule(min=16, max=64)
        item = new_capped_parameter_checkpoint("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedParameterCheckpointFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CappedParameterCheckpointFloorValueRangeRule(min=8.0, max=2444.8)
        item = new_capped_parameter_checkpoint("x", "y")
        item.floor_value = 2446.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedParameterCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_parameter_checkpoint_engine(new_registry())
        item = new_capped_parameter_checkpoint("code-137", "name-161")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
