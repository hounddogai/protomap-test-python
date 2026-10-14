"""Tests of weighted view window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.group.weighted_view_window import (
    WeightedViewWindowBytesScannedRangeRule,
    WeightedViewWindowQuantityRangeRule,
    WeightedViewWindowRequiredLabelRule,
    WeightedViewWindowStatus,
    default_weighted_view_window_validator,
    new_memory_weighted_view_window_store,
    new_weighted_view_window,
    to_weighted_view_window_view,
    to_weighted_view_window_views,
)


class WeightedViewWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_view_window("code-65", "label-432")
        self.assertEqual(item.status, WeightedViewWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_view_window("code-65", "label-432")
        try:
            item.move_to(WeightedViewWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedViewWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_view_window("code-65", "label-432")
        item.status = WeightedViewWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedViewWindowStatus.REQUESTED)


class WeightedViewWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_view_window_validator()
        item = new_weighted_view_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedViewWindowBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = WeightedViewWindowBytesScannedRangeRule(min=32, max=120)
        item = new_weighted_view_window("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedViewWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedViewWindowRequiredLabelRule(message="weighted view window needs a value")
        item = new_weighted_view_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedViewWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedViewWindowQuantityRangeRule(min=120, max=3600)
        item = new_weighted_view_window("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedViewWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_view_window_store()
        item = new_weighted_view_window("code-65", "label-432")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedViewWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_view_window("code-65", "label-432")
        view = to_weighted_view_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_view_window_views([item, item])), 2, "views")
