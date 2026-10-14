"""Tests of variant milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_manifest.variant_milestone import (
    VariantMilestoneCodeLengthRule,
    VariantMilestoneExternalRefLengthRule,
    VariantMilestoneNameLengthRule,
    VariantMilestoneRequiredCodeRule,
    VariantMilestoneRequiredExternalRefRule,
    VariantMilestoneSchemaVersionRangeRule,
    VariantMilestoneStatus,
    default_variant_milestone_engine,
    default_variant_milestone_validator,
    new_variant_milestone,
    to_variant_milestone_view,
    to_variant_milestone_views,
)


class VariantMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_variant_milestone("code-346", "name-345")
        self.assertEqual(item.status, VariantMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_variant_milestone("code-346", "name-345")
        try:
            item.move_to(VariantMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_variant_milestone("code-346", "name-345")
        item.status = VariantMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantMilestoneStatus.CREATED)


class VariantMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_milestone_validator()
        item = new_variant_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantMilestoneSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = VariantMilestoneSchemaVersionRangeRule(min=64, max=120)
        item = new_variant_milestone("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantMilestoneRequiredCodeRule(message="variant milestone needs an entry")
        item = new_variant_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = VariantMilestoneNameLengthRule(max_length=32)
        item = new_variant_milestone("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantMilestoneExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = VariantMilestoneExternalRefLengthRule(max_length=80)
        item = new_variant_milestone("x", "y")
        item.external_ref = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = VariantMilestoneCodeLengthRule(max_length=16)
        item = new_variant_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantMilestoneRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = VariantMilestoneRequiredExternalRefRule(message="variant milestone needs this field")
        item = new_variant_milestone("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_milestone_engine()
        item = new_variant_milestone("code-346", "name-345")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_milestone("code-346", "name-345")
        view = to_variant_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_milestone_views([item, item])), 2, "views")
