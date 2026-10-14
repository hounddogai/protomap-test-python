"""Tests of capped consent rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.group.capped_consent_rollup import (
    CappedConsentRollupStatus,
    default_capped_consent_rollup_engine,
    new_capped_consent_rollup,
    new_memory_capped_consent_rollup_store,
)
from acme_data.kit.flags import new_registry


class CappedConsentRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_consent_rollup("code-148", "title-174")
        self.assertEqual(item.status, CappedConsentRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_capped_consent_rollup("code-148", "title-174")
        try:
            item.move_to(CappedConsentRollupStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedConsentRollupStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_consent_rollup("code-148", "title-174")
        item.status = CappedConsentRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedConsentRollupStatus.DRAFT)


class MemoryCappedConsentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_consent_rollup_store()
        item = new_capped_consent_rollup("code-148", "title-174")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedConsentRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_consent_rollup_engine(new_registry())
        item = new_capped_consent_rollup("code-148", "title-174")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
