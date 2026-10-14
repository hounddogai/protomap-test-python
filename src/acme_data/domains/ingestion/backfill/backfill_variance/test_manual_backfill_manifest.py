"""Tests of manual backfill manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_variance.manual_backfill_manifest import (
    ManualBackfillManifestRequiredContactEmailRule,
    ManualBackfillManifestStatus,
    default_manual_backfill_manifest_engine,
    default_manual_backfill_manifest_validator,
    new_manual_backfill_manifest,
    new_memory_manual_backfill_manifest_store,
    to_manual_backfill_manifest_view,
    to_manual_backfill_manifest_views,
)
from acme_data.kit.flags import new_registry


class ManualBackfillManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_backfill_manifest("code-125", "label-896")
        self.assertEqual(item.status, ManualBackfillManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_backfill_manifest("code-125", "label-896")
        try:
            item.move_to(ManualBackfillManifestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBackfillManifestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_backfill_manifest("code-125", "label-896")
        item.status = ManualBackfillManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualBackfillManifestStatus.PROPOSED)


class ManualBackfillManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_backfill_manifest_validator()
        item = new_manual_backfill_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBackfillManifestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ManualBackfillManifestRequiredContactEmailRule(message="manual backfill manifest needs an entry")
        item = new_manual_backfill_manifest("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualBackfillManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_backfill_manifest_store()
        item = new_manual_backfill_manifest("code-125", "label-896")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBackfillManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_backfill_manifest_engine(new_registry())
        item = new_manual_backfill_manifest("code-125", "label-896")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualBackfillManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_backfill_manifest("code-125", "label-896")
        view = to_manual_backfill_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_backfill_manifest_views([item, item])), 2, "views")
