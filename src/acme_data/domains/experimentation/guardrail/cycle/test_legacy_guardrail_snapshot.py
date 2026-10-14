"""Tests of legacy guardrail snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.cycle.legacy_guardrail_snapshot import (
    LegacyGuardrailSnapshotStatus,
    default_legacy_guardrail_snapshot_engine,
    new_legacy_guardrail_snapshot,
    to_legacy_guardrail_snapshot_view,
    to_legacy_guardrail_snapshot_views,
)


class LegacyGuardrailSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_guardrail_snapshot("code-573", "title-373")
        self.assertEqual(item.status, LegacyGuardrailSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_legacy_guardrail_snapshot("code-573", "title-373")
        try:
            item.move_to(LegacyGuardrailSnapshotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyGuardrailSnapshotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_guardrail_snapshot("code-573", "title-373")
        item.status = LegacyGuardrailSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyGuardrailSnapshotStatus.PROPOSED)


class LegacyGuardrailSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_guardrail_snapshot_engine()
        item = new_legacy_guardrail_snapshot("code-573", "title-373")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyGuardrailSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_guardrail_snapshot("code-573", "title-373")
        view = to_legacy_guardrail_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_guardrail_snapshot_views([item, item])), 2, "views")
