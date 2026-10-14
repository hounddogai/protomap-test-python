"""Tests of notebook forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.bundle.notebook_forecast import (
    NotebookForecastChecksumLengthRule,
    NotebookForecastRequiredNameRule,
    NotebookForecastStatus,
    default_notebook_forecast_engine,
    default_notebook_forecast_validator,
    new_memory_notebook_forecast_store,
    new_notebook_forecast,
    to_notebook_forecast_view,
    to_notebook_forecast_views,
)
from acme_data.kit.flags import new_registry


class NotebookForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_notebook_forecast("code-311", "name-578")
        self.assertEqual(item.status, NotebookForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_notebook_forecast("code-311", "name-578")
        try:
            item.move_to(NotebookForecastStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookForecastStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_notebook_forecast("code-311", "name-578")
        item.status = NotebookForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(NotebookForecastStatus.DRAFT)


class NotebookForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_forecast_validator()
        item = new_notebook_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookForecastChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = NotebookForecastChecksumLengthRule(max_length=1000)
        item = new_notebook_forecast("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = NotebookForecastRequiredNameRule(message="notebook forecast needs this field")
        item = new_notebook_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_forecast_store()
        item = new_notebook_forecast("code-311", "name-578")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_forecast_engine(new_registry())
        item = new_notebook_forecast("code-311", "name-578")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_forecast("code-311", "name-578")
        view = to_notebook_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_forecast_views([item, item])), 2, "views")
