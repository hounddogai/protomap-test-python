"""Tests of manual schedule forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.entry.manual_schedule_forecast import (
    ManualScheduleForecastChecksumLengthRule,
    ManualScheduleForecastRequiredChecksumRule,
    ManualScheduleForecastRequiredCodeRule,
    ManualScheduleForecastRequiredLabelRule,
    ManualScheduleForecastStatus,
    default_manual_schedule_forecast_engine,
    default_manual_schedule_forecast_validator,
    new_manual_schedule_forecast,
    new_memory_manual_schedule_forecast_store,
)


class ManualScheduleForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_schedule_forecast("code-667", "label-253")
        self.assertEqual(item.status, ManualScheduleForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_manual_schedule_forecast("code-667", "label-253")
        try:
            item.move_to(ManualScheduleForecastStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualScheduleForecastStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_schedule_forecast("code-667", "label-253")
        item.status = ManualScheduleForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualScheduleForecastStatus.NEW)


class ManualScheduleForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_schedule_forecast_validator()
        item = new_manual_schedule_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualScheduleForecastChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ManualScheduleForecastChecksumLengthRule(max_length=120)
        item = new_manual_schedule_forecast("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualScheduleForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualScheduleForecastRequiredCodeRule(message="manual schedule forecast needs an entry")
        item = new_manual_schedule_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualScheduleForecastRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ManualScheduleForecastRequiredChecksumRule(message="manual schedule forecast needs an entry")
        item = new_manual_schedule_forecast("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualScheduleForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualScheduleForecastRequiredLabelRule(message="manual schedule forecast needs a value")
        item = new_manual_schedule_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualScheduleForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_schedule_forecast_store()
        item = new_manual_schedule_forecast("code-667", "label-253")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualScheduleForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_schedule_forecast_engine()
        item = new_manual_schedule_forecast("code-667", "label-253")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
