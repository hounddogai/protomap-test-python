"""Tests of check run notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.draft.check_run_notice import (
    CheckRunNoticeStatus,
    default_check_run_notice_engine,
    new_check_run_notice,
    new_memory_check_run_notice_store,
)
from acme_data.kit.flags import new_registry


class CheckRunNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_check_run_notice("code-243", "label-788")
        self.assertEqual(item.status, CheckRunNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_check_run_notice("code-243", "label-788")
        try:
            item.move_to(CheckRunNoticeStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunNoticeStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_check_run_notice("code-243", "label-788")
        item.status = CheckRunNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunNoticeStatus.CREATED)


class MemoryCheckRunNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_notice_store()
        item = new_check_run_notice("code-243", "label-788")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_notice_engine(new_registry())
        item = new_check_run_notice("code-243", "label-788")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
