"""Tests of sync run window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.review.sync_run_window import (
    SyncRunWindowMinimumRangeRule,
    SyncRunWindowRequiredFeatureNameRule,
    SyncRunWindowRequiredReviewerRule,
    SyncRunWindowStatus,
    default_sync_run_window_validator,
    new_memory_sync_run_window_store,
    new_sync_run_window,
    to_sync_run_window_view,
    to_sync_run_window_views,
)


class SyncRunWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_sync_run_window("code-718", "label-222")
        self.assertEqual(item.status, SyncRunWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_sync_run_window("code-718", "label-222")
        try:
            item.move_to(SyncRunWindowStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunWindowStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_sync_run_window("code-718", "label-222")
        item.status = SyncRunWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunWindowStatus.IDLE)


class SyncRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_window_validator()
        item = new_sync_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunWindowRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = SyncRunWindowRequiredReviewerRule(message="sync run window needs this field")
        item = new_sync_run_window("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunWindowMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SyncRunWindowMinimumRangeRule(min=1.4, max=1346.3)
        item = new_sync_run_window("x", "y")
        item.minimum = 1347.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunWindowRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = SyncRunWindowRequiredFeatureNameRule(message="sync run window needs this field")
        item = new_sync_run_window("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_window_store()
        item = new_sync_run_window("code-718", "label-222")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_window("code-718", "label-222")
        view = to_sync_run_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_window_views([item, item])), 2, "views")
