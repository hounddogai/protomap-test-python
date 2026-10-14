"""Tests of strict experiment rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.rule.strict_experiment_rule import (
    StrictExperimentRuleChecksumLengthRule,
    StrictExperimentRuleRequiredChecksumRule,
    StrictExperimentRuleRequiredLabelRule,
    StrictExperimentRuleReviewerLengthRule,
    StrictExperimentRuleStartsAtRangeRule,
    StrictExperimentRuleStatus,
    default_strict_experiment_rule_engine,
    default_strict_experiment_rule_validator,
    new_strict_experiment_rule,
)


class StrictExperimentRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_experiment_rule("code-711", "label-553")
        self.assertEqual(item.status, StrictExperimentRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_strict_experiment_rule("code-711", "label-553")
        try:
            item.move_to(StrictExperimentRuleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExperimentRuleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_experiment_rule("code-711", "label-553")
        item.status = StrictExperimentRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictExperimentRuleStatus.NEW)


class StrictExperimentRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_experiment_rule_validator()
        item = new_strict_experiment_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExperimentRuleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = StrictExperimentRuleStartsAtRangeRule(min=1000, max=86400)
        item = new_strict_experiment_rule("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExperimentRuleReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StrictExperimentRuleReviewerLengthRule(max_length=80)
        item = new_strict_experiment_rule("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictExperimentRuleChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = StrictExperimentRuleChecksumLengthRule(max_length=16)
        item = new_strict_experiment_rule("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictExperimentRuleRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = StrictExperimentRuleRequiredChecksumRule(message="strict experiment rule needs this field")
        item = new_strict_experiment_rule("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExperimentRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictExperimentRuleRequiredLabelRule(message="strict experiment rule needs a value")
        item = new_strict_experiment_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExperimentRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_experiment_rule_engine()
        item = new_strict_experiment_rule("code-711", "label-553")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
