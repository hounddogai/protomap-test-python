"""Tests of exposure tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_draft.exposure_tier import (
    ExposureTierStatus,
    new_exposure_tier,
    new_memory_exposure_tier_store,
)


class ExposureTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_tier("code-191", "title-865")
        self.assertEqual(item.status, ExposureTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_exposure_tier("code-191", "title-865")
        try:
            item.move_to(ExposureTierStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureTierStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_tier("code-191", "title-865")
        item.status = ExposureTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureTierStatus.NEW)


class MemoryExposureTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_tier_store()
        item = new_exposure_tier("code-191", "title-865")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
