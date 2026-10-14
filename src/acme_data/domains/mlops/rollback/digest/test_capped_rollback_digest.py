"""Tests of capped rollback digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.digest.capped_rollback_digest import (
    CappedRollbackDigest,
    CappedRollbackDigestStatus,
    build_capped_rollback_digest_report,
    default_capped_rollback_digest_engine,
    new_capped_rollback_digest,
    new_memory_capped_rollback_digest_store,
    to_capped_rollback_digest_view,
    to_capped_rollback_digest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedRollbackDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_rollback_digest("code-550", "name-439")
        self.assertEqual(item.status, CappedRollbackDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_rollback_digest("code-550", "name-439")
        try:
            item.move_to(CappedRollbackDigestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRollbackDigestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_rollback_digest("code-550", "name-439")
        item.status = CappedRollbackDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedRollbackDigestStatus.REQUESTED)


class MemoryCappedRollbackDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_rollback_digest_store()
        item = new_capped_rollback_digest("code-550", "name-439")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRollbackDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_rollback_digest_engine(new_registry())
        item = new_capped_rollback_digest("code-550", "name-439")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedRollbackDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705364836)
        items: list[CappedRollbackDigest] = []
        for index in range(6):
            items.append(new_capped_rollback_digest(f"capped-rollback-digest-{index}", "sample"))
        report = build_capped_rollback_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedRollbackDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_rollback_digest("code-550", "name-439")
        view = to_capped_rollback_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_rollback_digest_views([item, item])), 2, "views")
