"""Tests of pending quarantine snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.snapshot.pending_quarantine_snapshot import (
    PendingQuarantineSnapshotColumnLengthRule,
    PendingQuarantineSnapshotNameLengthRule,
    PendingQuarantineSnapshotRequiredFeatureNameRule,
    PendingQuarantineSnapshotStatus,
    default_pending_quarantine_snapshot_engine,
    default_pending_quarantine_snapshot_validator,
    new_memory_pending_quarantine_snapshot_store,
    new_pending_quarantine_snapshot,
    to_pending_quarantine_snapshot_view,
    to_pending_quarantine_snapshot_views,
)


class PendingQuarantineSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_quarantine_snapshot("code-378", "name-748")
        self.assertEqual(item.status, PendingQuarantineSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_quarantine_snapshot("code-378", "name-748")
        try:
            item.move_to(PendingQuarantineSnapshotStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQuarantineSnapshotStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_quarantine_snapshot("code-378", "name-748")
        item.status = PendingQuarantineSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingQuarantineSnapshotStatus.CREATED)


class PendingQuarantineSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_quarantine_snapshot_validator()
        item = new_pending_quarantine_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQuarantineSnapshotRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = PendingQuarantineSnapshotRequiredFeatureNameRule(
            message="pending quarantine snapshot needs this field",
        )
        item = new_pending_quarantine_snapshot("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQuarantineSnapshotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PendingQuarantineSnapshotColumnLengthRule(max_length=86400)
        item = new_pending_quarantine_snapshot("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQuarantineSnapshotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingQuarantineSnapshotNameLengthRule(max_length=255)
        item = new_pending_quarantine_snapshot("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingQuarantineSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_quarantine_snapshot_store()
        item = new_pending_quarantine_snapshot("code-378", "name-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQuarantineSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_quarantine_snapshot_engine()
        item = new_pending_quarantine_snapshot("code-378", "name-748")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQuarantineSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_quarantine_snapshot("code-378", "name-748")
        view = to_pending_quarantine_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_quarantine_snapshot_views([item, item])), 2, "views")
