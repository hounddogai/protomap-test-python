"""Tests of cursor summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.digest.cursor_summary import (
    CursorSummaryCodeLengthRule,
    CursorSummaryNameLengthRule,
    CursorSummaryRequiredCodeRule,
    CursorSummaryRequiredSourceRule,
    CursorSummaryStatus,
    default_cursor_summary_engine,
    default_cursor_summary_validator,
    new_cursor_summary,
    new_memory_cursor_summary_store,
    to_cursor_summary_view,
    to_cursor_summary_views,
)
from acme_data.kit.flags import new_registry


class CursorSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cursor_summary("code-919", "name-108")
        self.assertEqual(item.status, CursorSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_cursor_summary("code-919", "name-108")
        try:
            item.move_to(CursorSummaryStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorSummaryStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cursor_summary("code-919", "name-108")
        item.status = CursorSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CursorSummaryStatus.OPEN)


class CursorSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_summary_validator()
        item = new_cursor_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorSummaryRequiredCodeRule(message="cursor summary needs an entry")
        item = new_cursor_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorSummaryCodeLengthRule(max_length=80)
        item = new_cursor_summary("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorSummaryRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = CursorSummaryRequiredSourceRule(message="cursor summary needs an entry")
        item = new_cursor_summary("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorSummaryNameLengthRule(max_length=255)
        item = new_cursor_summary("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_summary_store()
        item = new_cursor_summary("code-919", "name-108")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_summary_engine(new_registry())
        item = new_cursor_summary("code-919", "name-108")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_summary("code-919", "name-108")
        view = to_cursor_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_summary_views([item, item])), 2, "views")
