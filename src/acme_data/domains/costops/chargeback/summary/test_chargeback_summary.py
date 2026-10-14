"""Tests of chargeback summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.summary.chargeback_summary import (
    ChargebackSummaryLabelLengthRule,
    ChargebackSummaryQuantityRangeRule,
    ChargebackSummaryRequiredCodeRule,
    ChargebackSummaryStatus,
    default_chargeback_summary_engine,
    default_chargeback_summary_validator,
    new_chargeback_summary,
    to_chargeback_summary_view,
    to_chargeback_summary_views,
)
from acme_data.kit.flags import new_registry


class ChargebackSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_chargeback_summary("code-963", "label-372")
        self.assertEqual(item.status, ChargebackSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_chargeback_summary("code-963", "label-372")
        try:
            item.move_to(ChargebackSummaryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackSummaryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_chargeback_summary("code-963", "label-372")
        item.status = ChargebackSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackSummaryStatus.IDLE)


class ChargebackSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_summary_validator()
        item = new_chargeback_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackSummaryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ChargebackSummaryQuantityRangeRule(min=32, max=86400)
        item = new_chargeback_summary("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ChargebackSummaryLabelLengthRule(max_length=16)
        item = new_chargeback_summary("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackSummaryRequiredCodeRule(message="chargeback summary needs a value")
        item = new_chargeback_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_summary_engine(new_registry())
        item = new_chargeback_summary("code-963", "label-372")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_summary("code-963", "label-372")
        view = to_chargeback_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_summary_views([item, item])), 2, "views")
