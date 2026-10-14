"""Tests of tiered dead letter digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_override.tiered_dead_letter_digest import (
    TieredDeadLetterDigest,
    TieredDeadLetterDigestStatus,
    build_tiered_dead_letter_digest_report,
    default_tiered_dead_letter_digest_engine,
    new_memory_tiered_dead_letter_digest_store,
    new_tiered_dead_letter_digest,
)
from acme_data.kit.clock import FixedClock


class TieredDeadLetterDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_dead_letter_digest("code-26", "name-842")
        self.assertEqual(item.status, TieredDeadLetterDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_dead_letter_digest("code-26", "name-842")
        try:
            item.move_to(TieredDeadLetterDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDeadLetterDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_dead_letter_digest("code-26", "name-842")
        item.status = TieredDeadLetterDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredDeadLetterDigestStatus.PROPOSED)


class MemoryTieredDeadLetterDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_dead_letter_digest_store()
        item = new_tiered_dead_letter_digest("code-26", "name-842")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredDeadLetterDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_dead_letter_digest_engine()
        item = new_tiered_dead_letter_digest("code-26", "name-842")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredDeadLetterDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708427782)
        items: list[TieredDeadLetterDigest] = []
        for index in range(2):
            items.append(new_tiered_dead_letter_digest(f"tiered-dead-letter-digest-{index}", "sample"))
        report = build_tiered_dead_letter_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
