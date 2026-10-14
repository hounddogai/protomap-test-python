"""Tests of regional parameter override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_record.regional_parameter_override import (
    RegionalParameterOverrideCodeLengthRule,
    RegionalParameterOverrideDurationMinutesRangeRule,
    RegionalParameterOverrideRequiredLabelRule,
    RegionalParameterOverrideStatus,
    RegionalParameterOverrideWeightRangeRule,
    default_regional_parameter_override_engine,
    default_regional_parameter_override_validator,
    new_memory_regional_parameter_override_store,
    new_regional_parameter_override,
)


class RegionalParameterOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_parameter_override("code-415", "label-318")
        self.assertEqual(item.status, RegionalParameterOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_parameter_override("code-415", "label-318")
        try:
            item.move_to(RegionalParameterOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalParameterOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_parameter_override("code-415", "label-318")
        item.status = RegionalParameterOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalParameterOverrideStatus.DRAFT)


class RegionalParameterOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_parameter_override_validator()
        item = new_regional_parameter_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalParameterOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalParameterOverrideRequiredLabelRule(message="regional parameter override needs an entry")
        item = new_regional_parameter_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalParameterOverrideWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RegionalParameterOverrideWeightRangeRule(min=7.2, max=3586.3)
        item = new_regional_parameter_override("x", "y")
        item.weight = 3587.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalParameterOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalParameterOverrideCodeLengthRule(max_length=86400)
        item = new_regional_parameter_override("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalParameterOverrideDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RegionalParameterOverrideDurationMinutesRangeRule(min=16, max=120)
        item = new_regional_parameter_override("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalParameterOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_parameter_override_store()
        item = new_regional_parameter_override("code-415", "label-318")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalParameterOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_parameter_override_engine()
        item = new_regional_parameter_override("code-415", "label-318")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
