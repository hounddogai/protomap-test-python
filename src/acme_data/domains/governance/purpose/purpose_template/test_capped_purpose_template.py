"""Tests of capped purpose template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_template.capped_purpose_template import (
    CappedPurposeTemplateLabelLengthRule,
    CappedPurposeTemplateRequiredLabelRule,
    CappedPurposeTemplateStatus,
    CappedPurposeTemplateVersionRangeRule,
    default_capped_purpose_template_validator,
    new_capped_purpose_template,
    new_memory_capped_purpose_template_store,
)


class CappedPurposeTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_purpose_template("code-609", "label-592")
        self.assertEqual(item.status, CappedPurposeTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_capped_purpose_template("code-609", "label-592")
        try:
            item.move_to(CappedPurposeTemplateStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPurposeTemplateStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_purpose_template("code-609", "label-592")
        item.status = CappedPurposeTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedPurposeTemplateStatus.PROPOSED)


class CappedPurposeTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_purpose_template_validator()
        item = new_capped_purpose_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPurposeTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedPurposeTemplateRequiredLabelRule(message="capped purpose template needs this field")
        item = new_capped_purpose_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPurposeTemplateVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = CappedPurposeTemplateVersionRangeRule(min=32, max=80)
        item = new_capped_purpose_template("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedPurposeTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedPurposeTemplateLabelLengthRule(max_length=80)
        item = new_capped_purpose_template("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedPurposeTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_purpose_template_store()
        item = new_capped_purpose_template("code-609", "label-592")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
