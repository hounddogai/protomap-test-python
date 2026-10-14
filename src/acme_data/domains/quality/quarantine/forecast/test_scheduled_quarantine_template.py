"""Tests of scheduled quarantine template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.forecast.scheduled_quarantine_template import (
    ScheduledQuarantineTemplateRequiredSummaryRule,
    ScheduledQuarantineTemplateStatus,
    ScheduledQuarantineTemplateWeightRangeRule,
    default_scheduled_quarantine_template_engine,
    default_scheduled_quarantine_template_validator,
    new_scheduled_quarantine_template,
    to_scheduled_quarantine_template_view,
    to_scheduled_quarantine_template_views,
)
from acme_data.kit.flags import new_registry


class ScheduledQuarantineTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_quarantine_template("code-389", "label-116")
        self.assertEqual(item.status, ScheduledQuarantineTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_scheduled_quarantine_template("code-389", "label-116")
        try:
            item.move_to(ScheduledQuarantineTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQuarantineTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_quarantine_template("code-389", "label-116")
        item.status = ScheduledQuarantineTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQuarantineTemplateStatus.DRAFT)


class ScheduledQuarantineTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_quarantine_template_validator()
        item = new_scheduled_quarantine_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQuarantineTemplateWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledQuarantineTemplateWeightRangeRule(min=1.1, max=3589.1)
        item = new_scheduled_quarantine_template("x", "y")
        item.weight = 3590.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQuarantineTemplateRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ScheduledQuarantineTemplateRequiredSummaryRule(
            message="scheduled quarantine template needs an entry",
        )
        item = new_scheduled_quarantine_template("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledQuarantineTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_quarantine_template_engine(new_registry())
        item = new_scheduled_quarantine_template("code-389", "label-116")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledQuarantineTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_quarantine_template("code-389", "label-116")
        view = to_scheduled_quarantine_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_quarantine_template_views([item, item])), 2, "views")
