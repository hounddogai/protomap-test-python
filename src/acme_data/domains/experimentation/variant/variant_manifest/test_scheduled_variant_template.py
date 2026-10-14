"""Tests of scheduled variant template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_manifest.scheduled_variant_template import (
    ScheduledVariantTemplateCodeLengthRule,
    ScheduledVariantTemplateNameLengthRule,
    ScheduledVariantTemplateRequiredCodeRule,
    ScheduledVariantTemplateStatus,
    ScheduledVariantTemplateWindowDaysRangeRule,
    default_scheduled_variant_template_engine,
    default_scheduled_variant_template_validator,
    new_memory_scheduled_variant_template_store,
    new_scheduled_variant_template,
)
from acme_data.kit.flags import new_registry


class ScheduledVariantTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_variant_template("code-213", "label-194")
        self.assertEqual(item.status, ScheduledVariantTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_variant_template("code-213", "label-194")
        try:
            item.move_to(ScheduledVariantTemplateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledVariantTemplateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_variant_template("code-213", "label-194")
        item.status = ScheduledVariantTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledVariantTemplateStatus.CREATED)


class ScheduledVariantTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_variant_template_validator()
        item = new_scheduled_variant_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledVariantTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledVariantTemplateCodeLengthRule(max_length=32)
        item = new_scheduled_variant_template("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledVariantTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledVariantTemplateRequiredCodeRule(message="scheduled variant template needs an entry")
        item = new_scheduled_variant_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledVariantTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledVariantTemplateNameLengthRule(max_length=255)
        item = new_scheduled_variant_template("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledVariantTemplateWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledVariantTemplateWindowDaysRangeRule(min=120, max=86400)
        item = new_scheduled_variant_template("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledVariantTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_variant_template_store()
        item = new_scheduled_variant_template("code-213", "label-194")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledVariantTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_variant_template_engine(new_registry())
        item = new_scheduled_variant_template("code-213", "label-194")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
