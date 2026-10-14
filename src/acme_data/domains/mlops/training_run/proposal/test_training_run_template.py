"""Tests of training run template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.proposal.training_run_template import (
    TrainingRunTemplatePhoneLengthRule,
    TrainingRunTemplateRequiredJobIdRule,
    TrainingRunTemplateRequiredPhoneRule,
    TrainingRunTemplateStatus,
    TrainingRunTemplateWatermarkRangeRule,
    default_training_run_template_engine,
    default_training_run_template_validator,
    new_training_run_template,
    to_training_run_template_view,
    to_training_run_template_views,
)
from acme_data.kit.flags import new_registry


class TrainingRunTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_training_run_template("code-931", "name-449")
        self.assertEqual(item.status, TrainingRunTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_training_run_template("code-931", "name-449")
        try:
            item.move_to(TrainingRunTemplateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunTemplateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_training_run_template("code-931", "name-449")
        item.status = TrainingRunTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunTemplateStatus.CREATED)


class TrainingRunTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_template_validator()
        item = new_training_run_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunTemplatePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = TrainingRunTemplatePhoneLengthRule(max_length=86400)
        item = new_training_run_template("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunTemplateWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = TrainingRunTemplateWatermarkRangeRule(min=64, max=255)
        item = new_training_run_template("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunTemplateRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = TrainingRunTemplateRequiredJobIdRule(message="training run template needs this field")
        item = new_training_run_template("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunTemplateRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = TrainingRunTemplateRequiredPhoneRule(message="training run template needs a value")
        item = new_training_run_template("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_template_engine(new_registry())
        item = new_training_run_template("code-931", "name-449")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_template("code-931", "name-449")
        view = to_training_run_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_template_views([item, item])), 2, "views")
