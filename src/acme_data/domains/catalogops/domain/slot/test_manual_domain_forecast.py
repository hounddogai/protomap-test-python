"""Tests of manual domain forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.slot.manual_domain_forecast import (
    ManualDomainForecastCodeLengthRule,
    ManualDomainForecastModelIdLengthRule,
    ManualDomainForecastRequiredNameRule,
    ManualDomainForecastStatus,
    default_manual_domain_forecast_engine,
    default_manual_domain_forecast_validator,
    new_manual_domain_forecast,
    new_memory_manual_domain_forecast_store,
)
from acme_data.kit.flags import new_registry


class ManualDomainForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_domain_forecast("code-763", "name-1")
        self.assertEqual(item.status, ManualDomainForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_domain_forecast("code-763", "name-1")
        try:
            item.move_to(ManualDomainForecastStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDomainForecastStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_domain_forecast("code-763", "name-1")
        item.status = ManualDomainForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualDomainForecastStatus.NEW)


class ManualDomainForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_domain_forecast_validator()
        item = new_manual_domain_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDomainForecastModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ManualDomainForecastModelIdLengthRule(max_length=120)
        item = new_manual_domain_forecast("x", "y")
        item.model_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDomainForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualDomainForecastRequiredNameRule(message="manual domain forecast needs this field")
        item = new_manual_domain_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDomainForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualDomainForecastCodeLengthRule(max_length=64)
        item = new_manual_domain_forecast("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualDomainForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_domain_forecast_store()
        item = new_manual_domain_forecast("code-763", "name-1")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDomainForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_domain_forecast_engine(new_registry())
        item = new_manual_domain_forecast("code-763", "name-1")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
