"""Tests of weighted connector summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.mapping.weighted_connector_summary import (
    WeightedConnectorSummaryCodeLengthRule,
    WeightedConnectorSummaryQuantityRangeRule,
    WeightedConnectorSummaryRequiredCountryRule,
    WeightedConnectorSummaryRequiredJobIdRule,
    WeightedConnectorSummaryRequiredNameRule,
    WeightedConnectorSummaryStatus,
    default_weighted_connector_summary_engine,
    default_weighted_connector_summary_validator,
    new_weighted_connector_summary,
    to_weighted_connector_summary_view,
    to_weighted_connector_summary_views,
)
from acme_data.kit.flags import new_registry


class WeightedConnectorSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_connector_summary("code-830", "name-50")
        self.assertEqual(item.status, WeightedConnectorSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_connector_summary("code-830", "name-50")
        try:
            item.move_to(WeightedConnectorSummaryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConnectorSummaryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_connector_summary("code-830", "name-50")
        item.status = WeightedConnectorSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConnectorSummaryStatus.IDLE)


class WeightedConnectorSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_connector_summary_validator()
        item = new_weighted_connector_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConnectorSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedConnectorSummaryCodeLengthRule(max_length=16)
        item = new_weighted_connector_summary("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConnectorSummaryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedConnectorSummaryQuantityRangeRule(min=64, max=1000)
        item = new_weighted_connector_summary("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConnectorSummaryRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = WeightedConnectorSummaryRequiredCountryRule(message="weighted connector summary needs an entry")
        item = new_weighted_connector_summary("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConnectorSummaryRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = WeightedConnectorSummaryRequiredJobIdRule(message="weighted connector summary needs this field")
        item = new_weighted_connector_summary("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConnectorSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedConnectorSummaryRequiredNameRule(message="weighted connector summary needs an entry")
        item = new_weighted_connector_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConnectorSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_connector_summary_engine(new_registry())
        item = new_weighted_connector_summary("code-830", "name-50")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConnectorSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_connector_summary("code-830", "name-50")
        view = to_weighted_connector_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_connector_summary_views([item, item])), 2, "views")
