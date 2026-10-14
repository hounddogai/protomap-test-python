"""Tests of scheduled consent adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_request.scheduled_consent_adjustment import (
    ScheduledConsentAdjustmentStatus,
    default_scheduled_consent_adjustment_engine,
    new_memory_scheduled_consent_adjustment_store,
    new_scheduled_consent_adjustment,
)
from acme_data.kit.flags import new_registry


class ScheduledConsentAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_consent_adjustment("code-183", "title-126")
        self.assertEqual(item.status, ScheduledConsentAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_consent_adjustment("code-183", "title-126")
        try:
            item.move_to(ScheduledConsentAdjustmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledConsentAdjustmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_consent_adjustment("code-183", "title-126")
        item.status = ScheduledConsentAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledConsentAdjustmentStatus.NEW)


class MemoryScheduledConsentAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_consent_adjustment_store()
        item = new_scheduled_consent_adjustment("code-183", "title-126")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledConsentAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_consent_adjustment_engine(new_registry())
        item = new_scheduled_consent_adjustment("code-183", "title-126")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
