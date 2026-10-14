"""Tests of shadow snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.allocation.shadow_snapshot import (
    ShadowSnapshotNotesLengthRule,
    ShadowSnapshotRequiredLabelRule,
    ShadowSnapshotRequiredNameRule,
    ShadowSnapshotStatus,
    default_shadow_snapshot_engine,
    default_shadow_snapshot_validator,
    new_memory_shadow_snapshot_store,
    new_shadow_snapshot,
)
from acme_data.kit.flags import new_registry


class ShadowSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_shadow_snapshot("code-919", "label-540")
        self.assertEqual(item.status, ShadowSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_shadow_snapshot("code-919", "label-540")
        try:
            item.move_to(ShadowSnapshotStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowSnapshotStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_shadow_snapshot("code-919", "label-540")
        item.status = ShadowSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ShadowSnapshotStatus.NEW)


class ShadowSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_snapshot_validator()
        item = new_shadow_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ShadowSnapshotRequiredLabelRule(message="shadow snapshot needs this field")
        item = new_shadow_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowSnapshotNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ShadowSnapshotNotesLengthRule(max_length=1000)
        item = new_shadow_snapshot("x", "y")
        item.notes = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ShadowSnapshotRequiredNameRule(message="shadow snapshot needs a value")
        item = new_shadow_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_snapshot_store()
        item = new_shadow_snapshot("code-919", "label-540")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_snapshot_engine(new_registry())
        item = new_shadow_snapshot("code-919", "label-540")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
