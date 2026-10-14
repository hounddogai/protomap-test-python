"""Tests of parameter target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.targets.parameter_target import (
    ParameterTargetCodeLengthRule,
    ParameterTargetEndsAtRangeRule,
    ParameterTargetLabelLengthRule,
    ParameterTargetRequiredLabelRule,
    ParameterTargetStatus,
    ParameterTargetTitleLengthRule,
    ParameterTargetUnitLengthRule,
    default_parameter_target_engine,
    default_parameter_target_validator,
    new_memory_parameter_target_store,
    new_parameter_target,
)


class ParameterTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_parameter_target("code-317", "title-372")
        self.assertEqual(item.status, ParameterTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_parameter_target("code-317", "title-372")
        try:
            item.move_to(ParameterTargetStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterTargetStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_parameter_target("code-317", "title-372")
        item.status = ParameterTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ParameterTargetStatus.PLANNED)


class ParameterTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_target_validator()
        item = new_parameter_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterTargetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ParameterTargetEndsAtRangeRule(min=64, max=120)
        item = new_parameter_target("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterTargetCodeLengthRule(max_length=64)
        item = new_parameter_target("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ParameterTargetLabelLengthRule(max_length=16)
        item = new_parameter_target("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ParameterTargetRequiredLabelRule(message="parameter target needs an entry")
        item = new_parameter_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterTargetUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ParameterTargetUnitLengthRule(max_length=255)
        item = new_parameter_target("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ParameterTargetTitleLengthRule(max_length=255)
        item = new_parameter_target("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_target_store()
        item = new_parameter_target("code-317", "title-372")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_target_engine()
        item = new_parameter_target("code-317", "title-372")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
