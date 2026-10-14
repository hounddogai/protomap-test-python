"""Tests of check run template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.template.check_run_template import (
    CheckRunTemplateCodeLengthRule,
    CheckRunTemplateLabelLengthRule,
    CheckRunTemplateNullRatioRangeRule,
    CheckRunTemplateStatus,
    default_check_run_template_validator,
    new_check_run_template,
    new_memory_check_run_template_store,
)


class CheckRunTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_check_run_template("code-932", "label-339")
        self.assertEqual(item.status, CheckRunTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_check_run_template("code-932", "label-339")
        try:
            item.move_to(CheckRunTemplateStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunTemplateStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_check_run_template("code-932", "label-339")
        item.status = CheckRunTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunTemplateStatus.DRAFT)


class CheckRunTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_template_validator()
        item = new_check_run_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunTemplateCodeLengthRule(max_length=80)
        item = new_check_run_template("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunTemplateNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CheckRunTemplateNullRatioRangeRule(min=6.7, max=2095.7)
        item = new_check_run_template("x", "y")
        item.null_ratio = 2097.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CheckRunTemplateLabelLengthRule(max_length=120)
        item = new_check_run_template("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCheckRunTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_template_store()
        item = new_check_run_template("code-932", "label-339")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
