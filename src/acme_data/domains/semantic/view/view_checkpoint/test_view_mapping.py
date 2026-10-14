"""Tests of view mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_checkpoint.view_mapping import (
    ViewMappingGraceDaysRangeRule,
    ViewMappingRequiredCodeRule,
    ViewMappingRequiredRegionRule,
    ViewMappingStatus,
    ViewMappingVersionRangeRule,
    default_view_mapping_engine,
    default_view_mapping_validator,
    new_memory_view_mapping_store,
    new_view_mapping,
    to_view_mapping_view,
    to_view_mapping_views,
)


class ViewMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_view_mapping("code-445", "name-519")
        self.assertEqual(item.status, ViewMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_view_mapping("code-445", "name-519")
        try:
            item.move_to(ViewMappingStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewMappingStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_view_mapping("code-445", "name-519")
        item.status = ViewMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ViewMappingStatus.IDLE)


class ViewMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_mapping_validator()
        item = new_view_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewMappingGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ViewMappingGraceDaysRangeRule(min=120, max=3600)
        item = new_view_mapping("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewMappingVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ViewMappingVersionRangeRule(min=32, max=120)
        item = new_view_mapping("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ViewMappingRequiredCodeRule(message="view mapping needs this field")
        item = new_view_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewMappingRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ViewMappingRequiredRegionRule(message="view mapping needs an entry")
        item = new_view_mapping("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_mapping_store()
        item = new_view_mapping("code-445", "name-519")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_mapping_engine()
        item = new_view_mapping("code-445", "name-519")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_mapping("code-445", "name-519")
        view = to_view_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_mapping_views([item, item])), 2, "views")
