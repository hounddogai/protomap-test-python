"""Tests of expectation adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.adjustment.expectation_adjustment import (
    ExpectationAdjustmentStatus,
    new_expectation_adjustment,
    new_memory_expectation_adjustment_store,
)


class ExpectationAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_expectation_adjustment("code-171", "label-680")
        self.assertEqual(item.status, ExpectationAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_expectation_adjustment("code-171", "label-680")
        try:
            item.move_to(ExpectationAdjustmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationAdjustmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_expectation_adjustment("code-171", "label-680")
        item.status = ExpectationAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationAdjustmentStatus.NEW)


class MemoryExpectationAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_adjustment_store()
        item = new_expectation_adjustment("code-171", "label-680")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
