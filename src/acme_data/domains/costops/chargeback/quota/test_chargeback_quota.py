"""Tests of chargeback quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.quota.chargeback_quota import (
    ChargebackQuotaStatus,
    default_chargeback_quota_engine,
    new_chargeback_quota,
    new_memory_chargeback_quota_store,
)


class ChargebackQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_chargeback_quota("code-942", "title-645")
        self.assertEqual(item.status, ChargebackQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_chargeback_quota("code-942", "title-645")
        try:
            item.move_to(ChargebackQuotaStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackQuotaStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_chargeback_quota("code-942", "title-645")
        item.status = ChargebackQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackQuotaStatus.OPEN)


class MemoryChargebackQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_quota_store()
        item = new_chargeback_quota("code-942", "title-645")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_quota_engine()
        item = new_chargeback_quota("code-942", "title-645")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
