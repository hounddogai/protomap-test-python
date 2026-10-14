"""Tests of global check run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.forecast.global_check_run_agreement import (
    GlobalCheckRunAgreementStatus,
    default_global_check_run_agreement_engine,
    new_global_check_run_agreement,
    new_memory_global_check_run_agreement_store,
    to_global_check_run_agreement_view,
    to_global_check_run_agreement_views,
)
from acme_data.kit.flags import new_registry


class GlobalCheckRunAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_check_run_agreement("code-813", "title-874")
        self.assertEqual(item.status, GlobalCheckRunAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_check_run_agreement("code-813", "title-874")
        try:
            item.move_to(GlobalCheckRunAgreementStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCheckRunAgreementStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_check_run_agreement("code-813", "title-874")
        item.status = GlobalCheckRunAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCheckRunAgreementStatus.REQUESTED)


class MemoryGlobalCheckRunAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_check_run_agreement_store()
        item = new_global_check_run_agreement("code-813", "title-874")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalCheckRunAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_check_run_agreement_engine(new_registry())
        item = new_global_check_run_agreement("code-813", "title-874")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalCheckRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_check_run_agreement("code-813", "title-874")
        view = to_global_check_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_check_run_agreement_views([item, item])), 2, "views")
