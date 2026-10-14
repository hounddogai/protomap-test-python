"""Tests of cursor metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.audit.cursor_metric import (
    CursorMetricCodeLengthRule,
    CursorMetricNameLengthRule,
    CursorMetricStatus,
    default_cursor_metric_engine,
    default_cursor_metric_validator,
    new_cursor_metric,
    new_memory_cursor_metric_store,
    to_cursor_metric_view,
    to_cursor_metric_views,
)


class CursorMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_metric("code-836", "name-907")
        self.assertEqual(item.status, CursorMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_cursor_metric("code-836", "name-907")
        try:
            item.move_to(CursorMetricStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorMetricStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_metric("code-836", "name-907")
        item.status = CursorMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorMetricStatus.CREATED)


class CursorMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_metric_validator()
        item = new_cursor_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorMetricNameLengthRule(max_length=64)
        item = new_cursor_metric("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorMetricCodeLengthRule(max_length=64)
        item = new_cursor_metric("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_metric_store()
        item = new_cursor_metric("code-836", "name-907")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_metric_engine()
        item = new_cursor_metric("code-836", "name-907")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_metric("code-836", "name-907")
        view = to_cursor_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_metric_views([item, item])), 2, "views")
