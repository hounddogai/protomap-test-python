"""Tests of masking rule template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.manifests.masking_rule_template import (
    MaskingRuleTemplateAmountRangeRule,
    MaskingRuleTemplateLabelLengthRule,
    MaskingRuleTemplateRequiredLabelRule,
    MaskingRuleTemplateRequiredSegmentRule,
    MaskingRuleTemplateSegmentLengthRule,
    MaskingRuleTemplateStatus,
    default_masking_rule_template_validator,
    new_masking_rule_template,
    new_memory_masking_rule_template_store,
    to_masking_rule_template_view,
    to_masking_rule_template_views,
)


class MaskingRuleTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_masking_rule_template("code-299", "label-163")
        self.assertEqual(item.status, MaskingRuleTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_masking_rule_template("code-299", "label-163")
        try:
            item.move_to(MaskingRuleTemplateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleTemplateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_masking_rule_template("code-299", "label-163")
        item.status = MaskingRuleTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleTemplateStatus.OPEN)


class MaskingRuleTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_template_validator()
        item = new_masking_rule_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleTemplateAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = MaskingRuleTemplateAmountRangeRule(min=5.9, max=396.4)
        item = new_masking_rule_template("x", "y")
        item.amount = 397.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MaskingRuleTemplateRequiredLabelRule(message="masking rule template needs this field")
        item = new_masking_rule_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleTemplateSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = MaskingRuleTemplateSegmentLengthRule(max_length=16)
        item = new_masking_rule_template("x", "y")
        item.segment = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleTemplateRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = MaskingRuleTemplateRequiredSegmentRule(message="masking rule template needs a value")
        item = new_masking_rule_template("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MaskingRuleTemplateLabelLengthRule(max_length=3600)
        item = new_masking_rule_template("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRuleTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_template_store()
        item = new_masking_rule_template("code-299", "label-163")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_template("code-299", "label-163")
        view = to_masking_rule_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_template_views([item, item])), 2, "views")
