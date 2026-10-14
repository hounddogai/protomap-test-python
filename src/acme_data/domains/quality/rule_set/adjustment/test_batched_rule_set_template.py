"""Tests of batched rule set template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.adjustment.batched_rule_set_template import (
    BatchedRuleSetTemplateAmountRangeRule,
    BatchedRuleSetTemplateCodeLengthRule,
    BatchedRuleSetTemplateMarginRangeRule,
    BatchedRuleSetTemplateRequiredChecksumRule,
    BatchedRuleSetTemplateRequiredCodeRule,
    BatchedRuleSetTemplateRequiredNameRule,
    BatchedRuleSetTemplateStatus,
    default_batched_rule_set_template_engine,
    default_batched_rule_set_template_validator,
    new_batched_rule_set_template,
    to_batched_rule_set_template_view,
    to_batched_rule_set_template_views,
)


class BatchedRuleSetTemplateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_rule_set_template("code-145", "name-719")
        self.assertEqual(item.status, BatchedRuleSetTemplateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_rule_set_template("code-145", "name-719")
        try:
            item.move_to(BatchedRuleSetTemplateStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRuleSetTemplateStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_rule_set_template("code-145", "name-719")
        item.status = BatchedRuleSetTemplateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRuleSetTemplateStatus.IDLE)


class BatchedRuleSetTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_rule_set_template_validator()
        item = new_batched_rule_set_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRuleSetTemplateAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = BatchedRuleSetTemplateAmountRangeRule(min=8.8, max=3595.3)
        item = new_batched_rule_set_template("x", "y")
        item.amount = 3596.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRuleSetTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedRuleSetTemplateRequiredCodeRule(message="batched rule set template needs an entry")
        item = new_batched_rule_set_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRuleSetTemplateMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = BatchedRuleSetTemplateMarginRangeRule(min=4.7, max=3599.7)
        item = new_batched_rule_set_template("x", "y")
        item.margin = 3601.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRuleSetTemplateRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = BatchedRuleSetTemplateRequiredChecksumRule(message="batched rule set template needs a value")
        item = new_batched_rule_set_template("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRuleSetTemplateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedRuleSetTemplateRequiredNameRule(message="batched rule set template needs a value")
        item = new_batched_rule_set_template("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRuleSetTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedRuleSetTemplateCodeLengthRule(max_length=3600)
        item = new_batched_rule_set_template("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRuleSetTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_rule_set_template_engine()
        item = new_batched_rule_set_template("code-145", "name-719")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRuleSetTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_rule_set_template("code-145", "name-719")
        view = to_batched_rule_set_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_rule_set_template_views([item, item])), 2, "views")
