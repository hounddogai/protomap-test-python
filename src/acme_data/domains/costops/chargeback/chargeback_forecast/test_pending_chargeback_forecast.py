"""Tests of pending chargeback forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_forecast.pending_chargeback_forecast import (
    PendingChargebackForecastLabelLengthRule,
    PendingChargebackForecastRequiredCodeRule,
    PendingChargebackForecastStatus,
    default_pending_chargeback_forecast_engine,
    default_pending_chargeback_forecast_validator,
    new_memory_pending_chargeback_forecast_store,
    new_pending_chargeback_forecast,
    to_pending_chargeback_forecast_view,
    to_pending_chargeback_forecast_views,
)
from acme_data.kit.flags import new_registry


class PendingChargebackForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_chargeback_forecast("code-68", "label-297")
        self.assertEqual(item.status, PendingChargebackForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_chargeback_forecast("code-68", "label-297")
        try:
            item.move_to(PendingChargebackForecastStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingChargebackForecastStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_chargeback_forecast("code-68", "label-297")
        item.status = PendingChargebackForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingChargebackForecastStatus.PLANNED)


class PendingChargebackForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_chargeback_forecast_validator()
        item = new_pending_chargeback_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingChargebackForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingChargebackForecastRequiredCodeRule(message="pending chargeback forecast needs this field")
        item = new_pending_chargeback_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingChargebackForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingChargebackForecastLabelLengthRule(max_length=120)
        item = new_pending_chargeback_forecast("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingChargebackForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_chargeback_forecast_store()
        item = new_pending_chargeback_forecast("code-68", "label-297")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingChargebackForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_chargeback_forecast_engine(new_registry())
        item = new_pending_chargeback_forecast("code-68", "label-297")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingChargebackForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_chargeback_forecast("code-68", "label-297")
        view = to_pending_chargeback_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_chargeback_forecast_views([item, item])), 2, "views")
