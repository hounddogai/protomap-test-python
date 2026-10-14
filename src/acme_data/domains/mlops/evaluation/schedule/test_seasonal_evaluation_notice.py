"""Tests of seasonal evaluation notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.schedule.seasonal_evaluation_notice import (
    SeasonalEvaluationNoticeStatus,
    default_seasonal_evaluation_notice_engine,
    new_memory_seasonal_evaluation_notice_store,
    new_seasonal_evaluation_notice,
    to_seasonal_evaluation_notice_view,
    to_seasonal_evaluation_notice_views,
)


class SeasonalEvaluationNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_evaluation_notice("code-261", "title-395")
        self.assertEqual(item.status, SeasonalEvaluationNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_seasonal_evaluation_notice("code-261", "title-395")
        try:
            item.move_to(SeasonalEvaluationNoticeStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalEvaluationNoticeStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_evaluation_notice("code-261", "title-395")
        item.status = SeasonalEvaluationNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalEvaluationNoticeStatus.OPEN)


class MemorySeasonalEvaluationNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_evaluation_notice_store()
        item = new_seasonal_evaluation_notice("code-261", "title-395")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalEvaluationNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_evaluation_notice_engine()
        item = new_seasonal_evaluation_notice("code-261", "title-395")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalEvaluationNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_evaluation_notice("code-261", "title-395")
        view = to_seasonal_evaluation_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_evaluation_notice_views([item, item])), 2, "views")
