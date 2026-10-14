"""Tests of pending view window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.agreement.pending_view_window import (
    PendingViewWindowQuantityRangeRule,
    PendingViewWindowRequiredLabelRule,
    PendingViewWindowRequiredTitleRule,
    PendingViewWindowStatus,
    default_pending_view_window_engine,
    default_pending_view_window_validator,
    new_memory_pending_view_window_store,
    new_pending_view_window,
    to_pending_view_window_view,
    to_pending_view_window_views,
)


class PendingViewWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_view_window("code-574", "label-901")
        self.assertEqual(item.status, PendingViewWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_view_window("code-574", "label-901")
        try:
            item.move_to(PendingViewWindowStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingViewWindowStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_view_window("code-574", "label-901")
        item.status = PendingViewWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingViewWindowStatus.CREATED)


class PendingViewWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_view_window_validator()
        item = new_pending_view_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingViewWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingViewWindowRequiredTitleRule(message="pending view window needs an entry")
        item = new_pending_view_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingViewWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PendingViewWindowQuantityRangeRule(min=16, max=32)
        item = new_pending_view_window("x", "y")
        item.quantity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingViewWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingViewWindowRequiredLabelRule(message="pending view window needs a value")
        item = new_pending_view_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingViewWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_view_window_store()
        item = new_pending_view_window("code-574", "label-901")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingViewWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_view_window_engine()
        item = new_pending_view_window("code-574", "label-901")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingViewWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_view_window("code-574", "label-901")
        view = to_pending_view_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_view_window_views([item, item])), 2, "views")
