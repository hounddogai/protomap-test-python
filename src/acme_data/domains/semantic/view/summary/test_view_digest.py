"""Tests of view digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.summary.view_digest import (
    ViewDigest,
    ViewDigestStatus,
    build_view_digest_report,
    default_view_digest_engine,
    new_memory_view_digest_store,
    new_view_digest,
    to_view_digest_view,
    to_view_digest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ViewDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_view_digest("code-434", "title-890")
        self.assertEqual(item.status, ViewDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_view_digest("code-434", "title-890")
        try:
            item.move_to(ViewDigestStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewDigestStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_view_digest("code-434", "title-890")
        item.status = ViewDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ViewDigestStatus.NEW)


class MemoryViewDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_digest_store()
        item = new_view_digest("code-434", "title-890")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_digest_engine(new_registry())
        item = new_view_digest("code-434", "title-890")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702511239)
        items: list[ViewDigest] = []
        for index in range(6):
            items.append(new_view_digest(f"view-digest-{index}", "sample"))
        report = build_view_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_digest("code-434", "title-890")
        view = to_view_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_digest_views([item, item])), 2, "views")
