"""Tests of check run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.checkpoint.check_run_estimate import (
    CheckRunEstimateStatus,
    default_check_run_estimate_engine,
    new_check_run_estimate,
    new_memory_check_run_estimate_store,
    to_check_run_estimate_view,
    to_check_run_estimate_views,
)
from acme_data.kit.flags import new_registry


class CheckRunEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_check_run_estimate("code-207", "label-443")
        self.assertEqual(item.status, CheckRunEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_check_run_estimate("code-207", "label-443")
        try:
            item.move_to(CheckRunEstimateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunEstimateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_check_run_estimate("code-207", "label-443")
        item.status = CheckRunEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunEstimateStatus.NEW)


class MemoryCheckRunEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_estimate_store()
        item = new_check_run_estimate("code-207", "label-443")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_estimate_engine(new_registry())
        item = new_check_run_estimate("code-207", "label-443")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_estimate("code-207", "label-443")
        view = to_check_run_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_estimate_views([item, item])), 2, "views")
