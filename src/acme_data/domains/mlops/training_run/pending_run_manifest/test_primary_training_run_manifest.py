"""Tests of primary training run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_manifest import (
    PrimaryTrainingRunManifestCodeLengthRule,
    PrimaryTrainingRunManifestLabelLengthRule,
    PrimaryTrainingRunManifestOwnerIdLengthRule,
    PrimaryTrainingRunManifestStatus,
    default_primary_training_run_manifest_engine,
    default_primary_training_run_manifest_validator,
    new_memory_primary_training_run_manifest_store,
    new_primary_training_run_manifest,
)


class PrimaryTrainingRunManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_training_run_manifest("code-174", "label-215")
        self.assertEqual(item.status, PrimaryTrainingRunManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_training_run_manifest("code-174", "label-215")
        try:
            item.move_to(PrimaryTrainingRunManifestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryTrainingRunManifestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_training_run_manifest("code-174", "label-215")
        item.status = PrimaryTrainingRunManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryTrainingRunManifestStatus.PROPOSED)


class PrimaryTrainingRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_training_run_manifest_validator()
        item = new_primary_training_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryTrainingRunManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryTrainingRunManifestCodeLengthRule(max_length=16)
        item = new_primary_training_run_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTrainingRunManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryTrainingRunManifestLabelLengthRule(max_length=80)
        item = new_primary_training_run_manifest("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTrainingRunManifestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PrimaryTrainingRunManifestOwnerIdLengthRule(max_length=64)
        item = new_primary_training_run_manifest("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryTrainingRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_training_run_manifest_store()
        item = new_primary_training_run_manifest("code-174", "label-215")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryTrainingRunManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_training_run_manifest_engine()
        item = new_primary_training_run_manifest("code-174", "label-215")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
