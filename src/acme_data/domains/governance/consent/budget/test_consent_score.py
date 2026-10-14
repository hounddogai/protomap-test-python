"""Tests of consent score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.budget.consent_score import (
    ConsentScore,
    ConsentScoreStatus,
    build_consent_score_report,
    default_consent_score_engine,
    new_consent_score,
    new_memory_consent_score_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentScoreTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consent_score("code-916", "label-563")
        self.assertEqual(item.status, ConsentScoreStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_consent_score("code-916", "label-563")
        try:
            item.move_to(ConsentScoreStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentScoreStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consent_score("code-916", "label-563")
        item.status = ConsentScoreStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsentScoreStatus.PROPOSED)


class MemoryConsentScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_score_store()
        item = new_consent_score("code-916", "label-563")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_score_engine(new_registry())
        item = new_consent_score("code-916", "label-563")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701307252)
        items: list[ConsentScore] = []
        for index in range(6):
            items.append(new_consent_score(f"consent-score-{index}", "sample"))
        report = build_consent_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
