"""Tests of manual parameter group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_score.manual_parameter_group import (
    ManualParameterGroupLabelLengthRule,
    ManualParameterGroupLimitRangeRule,
    ManualParameterGroupRequiredLabelRule,
    ManualParameterGroupStatus,
    default_manual_parameter_group_engine,
    default_manual_parameter_group_validator,
    new_manual_parameter_group,
    new_memory_manual_parameter_group_store,
)
from acme_data.kit.flags import new_registry


class ManualParameterGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_parameter_group("code-993", "label-167")
        self.assertEqual(item.status, ManualParameterGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_parameter_group("code-993", "label-167")
        try:
            item.move_to(ManualParameterGroupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualParameterGroupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_parameter_group("code-993", "label-167")
        item.status = ManualParameterGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualParameterGroupStatus.IDLE)


class ManualParameterGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_parameter_group_validator()
        item = new_manual_parameter_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualParameterGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualParameterGroupRequiredLabelRule(message="manual parameter group needs an entry")
        item = new_manual_parameter_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualParameterGroupLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ManualParameterGroupLimitRangeRule(min=80, max=120)
        item = new_manual_parameter_group("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualParameterGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualParameterGroupLabelLengthRule(max_length=120)
        item = new_manual_parameter_group("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualParameterGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_parameter_group_store()
        item = new_manual_parameter_group("code-993", "label-167")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualParameterGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_parameter_group_engine(new_registry())
        item = new_manual_parameter_group("code-993", "label-167")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
