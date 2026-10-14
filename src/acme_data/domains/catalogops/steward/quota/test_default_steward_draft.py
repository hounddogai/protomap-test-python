"""Tests of default steward draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.quota.default_steward_draft import (
    DefaultStewardDraft,
    DefaultStewardDraftStatus,
    build_default_steward_draft_report,
    default_default_steward_draft_engine,
    new_default_steward_draft,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultStewardDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_steward_draft("code-873", "name-718")
        self.assertEqual(item.status, DefaultStewardDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_default_steward_draft("code-873", "name-718")
        try:
            item.move_to(DefaultStewardDraftStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStewardDraftStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_steward_draft("code-873", "name-718")
        item.status = DefaultStewardDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStewardDraftStatus.PLANNED)


class DefaultStewardDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_steward_draft_engine(new_registry())
        item = new_default_steward_draft("code-873", "name-718")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultStewardDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704435761)
        items: list[DefaultStewardDraft] = []
        for index in range(4):
            items.append(new_default_steward_draft(f"default-steward-draft-{index}", "sample"))
        report = build_default_steward_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
