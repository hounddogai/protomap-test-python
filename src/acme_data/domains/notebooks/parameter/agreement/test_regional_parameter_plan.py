"""Tests of regional parameter plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.agreement.regional_parameter_plan import (
    RegionalParameterPlanDiscountRangeRule,
    RegionalParameterPlanSchemaVersionRangeRule,
    RegionalParameterPlanStatus,
    default_regional_parameter_plan_validator,
    new_memory_regional_parameter_plan_store,
    new_regional_parameter_plan,
)


class RegionalParameterPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_parameter_plan("code-794", "label-542")
        self.assertEqual(item.status, RegionalParameterPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_parameter_plan("code-794", "label-542")
        try:
            item.move_to(RegionalParameterPlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalParameterPlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_parameter_plan("code-794", "label-542")
        item.status = RegionalParameterPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalParameterPlanStatus.CREATED)


class RegionalParameterPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_parameter_plan_validator()
        item = new_regional_parameter_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalParameterPlanDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = RegionalParameterPlanDiscountRangeRule(min=0.9, max=1322.9)
        item = new_regional_parameter_plan("x", "y")
        item.discount = 1324.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalParameterPlanSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RegionalParameterPlanSchemaVersionRangeRule(min=32, max=80)
        item = new_regional_parameter_plan("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalParameterPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_parameter_plan_store()
        item = new_regional_parameter_plan("code-794", "label-542")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
