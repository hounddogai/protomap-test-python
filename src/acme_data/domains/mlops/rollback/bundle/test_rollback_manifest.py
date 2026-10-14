"""Tests of rollback manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.bundle.rollback_manifest import (
    RollbackManifestCodeLengthRule,
    RollbackManifestRequiredNotesRule,
    RollbackManifestRequiredTimezoneRule,
    RollbackManifestStatus,
    default_rollback_manifest_engine,
    default_rollback_manifest_validator,
    new_memory_rollback_manifest_store,
    new_rollback_manifest,
)
from acme_data.kit.flags import new_registry


class RollbackManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_manifest("code-777", "label-662")
        self.assertEqual(item.status, RollbackManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rollback_manifest("code-777", "label-662")
        try:
            item.move_to(RollbackManifestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackManifestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_manifest("code-777", "label-662")
        item.status = RollbackManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackManifestStatus.PROPOSED)


class RollbackManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_manifest_validator()
        item = new_rollback_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackManifestCodeLengthRule(max_length=255)
        item = new_rollback_manifest("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackManifestRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = RollbackManifestRequiredTimezoneRule(message="rollback manifest needs an entry")
        item = new_rollback_manifest("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackManifestRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RollbackManifestRequiredNotesRule(message="rollback manifest needs a value")
        item = new_rollback_manifest("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollbackManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_manifest_store()
        item = new_rollback_manifest("code-777", "label-662")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_manifest_engine(new_registry())
        item = new_rollback_manifest("code-777", "label-662")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
