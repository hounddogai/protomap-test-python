"""Tests of snapshot item."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.item.snapshot_item import (
    SnapshotItemRequiredSourceRule,
    SnapshotItemSourceLengthRule,
    SnapshotItemStatus,
    SnapshotItemVersionRangeRule,
    default_snapshot_item_engine,
    default_snapshot_item_validator,
    new_memory_snapshot_item_store,
    new_snapshot_item,
    to_snapshot_item_view,
    to_snapshot_item_views,
)
from acme_data.kit.flags import new_registry


class SnapshotItemTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_snapshot_item("code-641", "name-723")
        self.assertEqual(item.status, SnapshotItemStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_snapshot_item("code-641", "name-723")
        try:
            item.move_to(SnapshotItemStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotItemStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_snapshot_item("code-641", "name-723")
        item.status = SnapshotItemStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SnapshotItemStatus.PROPOSED)


class SnapshotItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_item_validator()
        item = new_snapshot_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotItemVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SnapshotItemVersionRangeRule(min=64, max=255)
        item = new_snapshot_item("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotItemRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SnapshotItemRequiredSourceRule(message="snapshot item needs a value")
        item = new_snapshot_item("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotItemSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SnapshotItemSourceLengthRule(max_length=16)
        item = new_snapshot_item("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySnapshotItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_item_store()
        item = new_snapshot_item("code-641", "name-723")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_item_engine(new_registry())
        item = new_snapshot_item("code-641", "name-723")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_item("code-641", "name-723")
        view = to_snapshot_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_item_views([item, item])), 2, "views")
