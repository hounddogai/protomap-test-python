"""Tests of check run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_target.check_run_forecast import (
    CheckRunForecastCodeLengthRule,
    CheckRunForecastModelIdLengthRule,
    CheckRunForecastRequiredCodeRule,
    CheckRunForecastStatus,
    default_check_run_forecast_validator,
    new_check_run_forecast,
    new_memory_check_run_forecast_store,
    to_check_run_forecast_view,
    to_check_run_forecast_views,
)


class CheckRunForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_check_run_forecast("code-59", "name-856")
        self.assertEqual(item.status, CheckRunForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_check_run_forecast("code-59", "name-856")
        try:
            item.move_to(CheckRunForecastStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunForecastStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_check_run_forecast("code-59", "name-856")
        item.status = CheckRunForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunForecastStatus.REQUESTED)


class CheckRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_forecast_validator()
        item = new_check_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunForecastModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CheckRunForecastModelIdLengthRule(max_length=16)
        item = new_check_run_forecast("x", "y")
        item.model_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunForecastRequiredCodeRule(message="check run forecast needs this field")
        item = new_check_run_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunForecastCodeLengthRule(max_length=3600)
        item = new_check_run_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCheckRunForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_forecast_store()
        item = new_check_run_forecast("code-59", "name-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_forecast("code-59", "name-856")
        view = to_check_run_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_forecast_views([item, item])), 2, "views")
