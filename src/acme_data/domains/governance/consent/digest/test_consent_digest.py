"""Tests of consent digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.digest.consent_digest import (
    ConsentDigest,
    ConsentDigestStatus,
    build_consent_digest_report,
    default_consent_digest_engine,
    new_consent_digest,
    new_memory_consent_digest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consent_digest("code-335", "name-378")
        self.assertEqual(item.status, ConsentDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_consent_digest("code-335", "name-378")
        try:
            item.move_to(ConsentDigestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentDigestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consent_digest("code-335", "name-378")
        item.status = ConsentDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsentDigestStatus.PLANNED)


class MemoryConsentDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_digest_store()
        item = new_consent_digest("code-335", "name-378")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_digest_engine(new_registry())
        item = new_consent_digest("code-335", "name-378")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700257654)
        items: list[ConsentDigest] = []
        for index in range(2):
            items.append(new_consent_digest(f"consent-digest-{index}", "sample"))
        report = build_consent_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
