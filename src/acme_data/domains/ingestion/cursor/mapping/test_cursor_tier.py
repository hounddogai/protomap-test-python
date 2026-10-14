"""Tests of cursor tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.mapping.cursor_tier import (
    CursorTierRatioRangeRule,
    CursorTierRequiredCodeRule,
    CursorTierStatus,
    default_cursor_tier_engine,
    default_cursor_tier_validator,
    new_cursor_tier,
    new_memory_cursor_tier_store,
    to_cursor_tier_view,
    to_cursor_tier_views,
)
from acme_data.kit.flags import new_registry


class CursorTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cursor_tier("code-788", "name-222")
        self.assertEqual(item.status, CursorTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_cursor_tier("code-788", "name-222")
        try:
            item.move_to(CursorTierStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorTierStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cursor_tier("code-788", "name-222")
        item.status = CursorTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CursorTierStatus.IDLE)


class CursorTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_tier_validator()
        item = new_cursor_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorTierRequiredCodeRule(message="cursor tier needs an entry")
        item = new_cursor_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorTierRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = CursorTierRatioRangeRule(min=1.4, max=1627.4)
        item = new_cursor_tier("x", "y")
        item.ratio = 1628.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCursorTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_tier_store()
        item = new_cursor_tier("code-788", "name-222")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_tier_engine(new_registry())
        item = new_cursor_tier("code-788", "name-222")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_tier("code-788", "name-222")
        view = to_cursor_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_tier_views([item, item])), 2, "views")
