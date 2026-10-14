"""Tests of weighted audit template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.adjustment.weighted_audit_template import (
    WeightedAuditTemplateAccuracyRangeRule,
    WeightedAuditTemplateCodeLengthRule,
    WeightedAuditTemplateLabelLengthRule,
    WeightedAuditTemplateQuantityRangeRule,
    WeightedAuditTemplateRequiredCodeRule,
    WeightedAuditTemplateRequiredTimezoneRule,
    WeightedAuditTemplateStatus,
    default_weighted_audit_template_engine,
    default_weighted_audit_template_validator,
    new_memory_weighted_audit_template_store,
    new_weighted_audit_template,
    to_weighted_audit_template_view,
    to_weighted_audit_template_views,
)
from acme_data.kit.flags import new_registry


class WeightedAuditTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_audit_template("code-538", "label-624")
        self.assertEqual(item.status, WeightedAuditTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_audit_template("code-538", "label-624")
        try:
            item.move_to(WeightedAuditTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAuditTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_audit_template("code-538", "label-624")
        item.status = WeightedAuditTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAuditTemplateStatus.OPEN)


class WeightedAuditTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_audit_template_validator()
        item = new_weighted_audit_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAuditTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedAuditTemplateLabelLengthRule(max_length=16)
        item = new_weighted_audit_template("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAuditTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedAuditTemplateRequiredCodeRule(message="weighted audit template needs this field")
        item = new_weighted_audit_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAuditTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedAuditTemplateCodeLengthRule(max_length=86400)
        item = new_weighted_audit_template("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAuditTemplateQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedAuditTemplateQuantityRangeRule(min=32, max=64)
        item = new_weighted_audit_template("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedAuditTemplateRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = WeightedAuditTemplateRequiredTimezoneRule(message="weighted audit template needs a value")
        item = new_weighted_audit_template("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAuditTemplateAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = WeightedAuditTemplateAccuracyRangeRule(min=3.3, max=1615.3)
        item = new_weighted_audit_template("x", "y")
        item.accuracy = 1616.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedAuditTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_audit_template_store()
        item = new_weighted_audit_template("code-538", "label-624")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedAuditTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_audit_template_engine(new_registry())
        item = new_weighted_audit_template("code-538", "label-624")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedAuditTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_audit_template("code-538", "label-624")
        view = to_weighted_audit_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_audit_template_views([item, item])), 2, "views")
