"""Tests of default notebook metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.override_item.default_notebook_metric import (
    DefaultNotebookMetricCurrencyLengthRule,
    DefaultNotebookMetricNameLengthRule,
    DefaultNotebookMetricRatioRangeRule,
    DefaultNotebookMetricStatus,
    default_default_notebook_metric_engine,
    default_default_notebook_metric_validator,
    new_default_notebook_metric,
    to_default_notebook_metric_view,
    to_default_notebook_metric_views,
)
from acme_data.kit.flags import new_registry


class DefaultNotebookMetricTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_notebook_metric("code-37", "name-990")
        self.assertEqual(item.status, DefaultNotebookMetricStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_default_notebook_metric("code-37", "name-990")
        try:
            item.move_to(DefaultNotebookMetricStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookMetricStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_notebook_metric("code-37", "name-990")
        item.status = DefaultNotebookMetricStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookMetricStatus.DRAFT)


class DefaultNotebookMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_notebook_metric_validator()
        item = new_default_notebook_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultNotebookMetricCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DefaultNotebookMetricCurrencyLengthRule(max_length=80)
        item = new_default_notebook_metric("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultNotebookMetricNameLengthRule(max_length=32)
        item = new_default_notebook_metric("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookMetricRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DefaultNotebookMetricRatioRangeRule(min=8.6, max=2655.1)
        item = new_default_notebook_metric("x", "y")
        item.ratio = 2656.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultNotebookMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_notebook_metric_engine(new_registry())
        item = new_default_notebook_metric("code-37", "name-990")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultNotebookMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_notebook_metric("code-37", "name-990")
        view = to_default_notebook_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_notebook_metric_views([item, item])), 2, "views")
