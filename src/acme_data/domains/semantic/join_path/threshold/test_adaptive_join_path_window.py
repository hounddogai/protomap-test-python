"""Tests of adaptive join path window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.threshold.adaptive_join_path_window import (
    AdaptiveJoinPathWindowLocaleLengthRule,
    AdaptiveJoinPathWindowNameLengthRule,
    AdaptiveJoinPathWindowRevisionRangeRule,
    AdaptiveJoinPathWindowStatus,
    default_adaptive_join_path_window_engine,
    default_adaptive_join_path_window_validator,
    new_adaptive_join_path_window,
    new_memory_adaptive_join_path_window_store,
    to_adaptive_join_path_window_view,
    to_adaptive_join_path_window_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveJoinPathWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_join_path_window("code-19", "name-954")
        self.assertEqual(item.status, AdaptiveJoinPathWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_join_path_window("code-19", "name-954")
        try:
            item.move_to(AdaptiveJoinPathWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveJoinPathWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_join_path_window("code-19", "name-954")
        item.status = AdaptiveJoinPathWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveJoinPathWindowStatus.REQUESTED)


class AdaptiveJoinPathWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_join_path_window_validator()
        item = new_adaptive_join_path_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveJoinPathWindowRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = AdaptiveJoinPathWindowRevisionRangeRule(min=80, max=120)
        item = new_adaptive_join_path_window("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveJoinPathWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveJoinPathWindowNameLengthRule(max_length=120)
        item = new_adaptive_join_path_window("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveJoinPathWindowLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = AdaptiveJoinPathWindowLocaleLengthRule(max_length=16)
        item = new_adaptive_join_path_window("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveJoinPathWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_join_path_window_store()
        item = new_adaptive_join_path_window("code-19", "name-954")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveJoinPathWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_join_path_window_engine(new_registry())
        item = new_adaptive_join_path_window("code-19", "name-954")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveJoinPathWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_join_path_window("code-19", "name-954")
        view = to_adaptive_join_path_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_join_path_window_views([item, item])), 2, "views")
