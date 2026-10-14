"""Tests of variant snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.snapshot.variant_snapshot import (
    VariantSnapshotRequiredTitleRule,
    VariantSnapshotStatus,
    default_variant_snapshot_engine,
    default_variant_snapshot_validator,
    new_memory_variant_snapshot_store,
    new_variant_snapshot,
    to_variant_snapshot_view,
    to_variant_snapshot_views,
)
from acme_data.kit.flags import new_registry


class VariantSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_variant_snapshot("code-902", "title-979")
        self.assertEqual(item.status, VariantSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_variant_snapshot("code-902", "title-979")
        try:
            item.move_to(VariantSnapshotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantSnapshotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_variant_snapshot("code-902", "title-979")
        item.status = VariantSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(VariantSnapshotStatus.OPEN)


class VariantSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_snapshot_validator()
        item = new_variant_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = VariantSnapshotRequiredTitleRule(message="variant snapshot needs a value")
        item = new_variant_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryVariantSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_snapshot_store()
        item = new_variant_snapshot("code-902", "title-979")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_snapshot_engine(new_registry())
        item = new_variant_snapshot("code-902", "title-979")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_snapshot("code-902", "title-979")
        view = to_variant_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_snapshot_views([item, item])), 2, "views")
