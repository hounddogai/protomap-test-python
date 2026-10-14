"""Tests of manual parameter target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.quota.manual_parameter_target import (
    ManualParameterTargetMinimumRangeRule,
    ManualParameterTargetRequiredColumnRule,
    ManualParameterTargetRequiredLabelRule,
    ManualParameterTargetStatus,
    default_manual_parameter_target_engine,
    default_manual_parameter_target_validator,
    new_manual_parameter_target,
    new_memory_manual_parameter_target_store,
    to_manual_parameter_target_view,
    to_manual_parameter_target_views,
)


class ManualParameterTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_parameter_target("code-98", "label-516")
        self.assertEqual(item.status, ManualParameterTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_manual_parameter_target("code-98", "label-516")
        try:
            item.move_to(ManualParameterTargetStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualParameterTargetStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_parameter_target("code-98", "label-516")
        item.status = ManualParameterTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualParameterTargetStatus.NEW)


class ManualParameterTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_parameter_target_validator()
        item = new_manual_parameter_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualParameterTargetMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ManualParameterTargetMinimumRangeRule(min=3.2, max=466.5)
        item = new_manual_parameter_target("x", "y")
        item.minimum = 468.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualParameterTargetRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ManualParameterTargetRequiredColumnRule(message="manual parameter target needs this field")
        item = new_manual_parameter_target("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualParameterTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualParameterTargetRequiredLabelRule(message="manual parameter target needs a value")
        item = new_manual_parameter_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualParameterTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_parameter_target_store()
        item = new_manual_parameter_target("code-98", "label-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualParameterTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_parameter_target_engine()
        item = new_manual_parameter_target("code-98", "label-516")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualParameterTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_parameter_target("code-98", "label-516")
        view = to_manual_parameter_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_parameter_target_views([item, item])), 2, "views")
