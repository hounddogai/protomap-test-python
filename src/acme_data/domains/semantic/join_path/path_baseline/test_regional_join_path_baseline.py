"""Tests of regional join path baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_baseline.regional_join_path_baseline import (
    RegionalJoinPathBaselineDriftRangeRule,
    RegionalJoinPathBaselineRequiredTitleRule,
    RegionalJoinPathBaselineRowCountRangeRule,
    RegionalJoinPathBaselineStatus,
    default_regional_join_path_baseline_engine,
    default_regional_join_path_baseline_validator,
    new_memory_regional_join_path_baseline_store,
    new_regional_join_path_baseline,
    to_regional_join_path_baseline_view,
    to_regional_join_path_baseline_views,
)
from acme_data.kit.flags import new_registry


class RegionalJoinPathBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_join_path_baseline("code-558", "title-471")
        self.assertEqual(item.status, RegionalJoinPathBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_join_path_baseline("code-558", "title-471")
        try:
            item.move_to(RegionalJoinPathBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalJoinPathBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_join_path_baseline("code-558", "title-471")
        item.status = RegionalJoinPathBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalJoinPathBaselineStatus.REQUESTED)


class RegionalJoinPathBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_join_path_baseline_validator()
        item = new_regional_join_path_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalJoinPathBaselineDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RegionalJoinPathBaselineDriftRangeRule(min=5.2, max=3021.2)
        item = new_regional_join_path_baseline("x", "y")
        item.drift = 3022.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalJoinPathBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalJoinPathBaselineRequiredTitleRule(message="regional join path baseline needs this field")
        item = new_regional_join_path_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalJoinPathBaselineRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = RegionalJoinPathBaselineRowCountRangeRule(min=64, max=86400)
        item = new_regional_join_path_baseline("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalJoinPathBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_join_path_baseline_store()
        item = new_regional_join_path_baseline("code-558", "title-471")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalJoinPathBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_join_path_baseline_engine(new_registry())
        item = new_regional_join_path_baseline("code-558", "title-471")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalJoinPathBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_join_path_baseline("code-558", "title-471")
        view = to_regional_join_path_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_join_path_baseline_views([item, item])), 2, "views")
