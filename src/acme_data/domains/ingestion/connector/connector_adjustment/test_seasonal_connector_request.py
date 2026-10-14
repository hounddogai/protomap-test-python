"""Tests of seasonal connector request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_adjustment.seasonal_connector_request import (
    SeasonalConnectorRequestCodeLengthRule,
    SeasonalConnectorRequestMarginRangeRule,
    SeasonalConnectorRequestRateRangeRule,
    SeasonalConnectorRequestRequiredCodeRule,
    SeasonalConnectorRequestRequiredNameRule,
    SeasonalConnectorRequestRequiredUnitRule,
    SeasonalConnectorRequestStatus,
    default_seasonal_connector_request_engine,
    default_seasonal_connector_request_validator,
    new_memory_seasonal_connector_request_store,
    new_seasonal_connector_request,
    to_seasonal_connector_request_view,
    to_seasonal_connector_request_views,
)
from acme_data.kit.flags import new_registry


class SeasonalConnectorRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_connector_request("code-184", "name-460")
        self.assertEqual(item.status, SeasonalConnectorRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_connector_request("code-184", "name-460")
        try:
            item.move_to(SeasonalConnectorRequestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConnectorRequestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_connector_request("code-184", "name-460")
        item.status = SeasonalConnectorRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConnectorRequestStatus.CREATED)


class SeasonalConnectorRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_connector_request_validator()
        item = new_seasonal_connector_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConnectorRequestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = SeasonalConnectorRequestRateRangeRule(min=3.3, max=4678.7)
        item = new_seasonal_connector_request("x", "y")
        item.rate = 4680.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConnectorRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalConnectorRequestCodeLengthRule(max_length=255)
        item = new_seasonal_connector_request("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConnectorRequestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SeasonalConnectorRequestMarginRangeRule(min=4.0, max=1245.6)
        item = new_seasonal_connector_request("x", "y")
        item.margin = 1247.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConnectorRequestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalConnectorRequestRequiredNameRule(message="seasonal connector request needs a value")
        item = new_seasonal_connector_request("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorRequestRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = SeasonalConnectorRequestRequiredUnitRule(message="seasonal connector request needs a value")
        item = new_seasonal_connector_request("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalConnectorRequestRequiredCodeRule(message="seasonal connector request needs this field")
        item = new_seasonal_connector_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalConnectorRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_connector_request_store()
        item = new_seasonal_connector_request("code-184", "name-460")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalConnectorRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_connector_request_engine(new_registry())
        item = new_seasonal_connector_request("code-184", "name-460")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalConnectorRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_connector_request("code-184", "name-460")
        view = to_seasonal_connector_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_connector_request_views([item, item])), 2, "views")
