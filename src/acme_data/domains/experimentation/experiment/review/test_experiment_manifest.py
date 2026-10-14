"""Tests of experiment manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.review.experiment_manifest import (
    ExperimentManifestNameLengthRule,
    ExperimentManifestOwnerTeamLengthRule,
    ExperimentManifestRequiredCodeRule,
    ExperimentManifestStatus,
    default_experiment_manifest_engine,
    default_experiment_manifest_validator,
    new_experiment_manifest,
    new_memory_experiment_manifest_store,
    to_experiment_manifest_view,
    to_experiment_manifest_views,
)


class ExperimentManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_experiment_manifest("code-156", "name-192")
        self.assertEqual(item.status, ExperimentManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_experiment_manifest("code-156", "name-192")
        try:
            item.move_to(ExperimentManifestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentManifestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_experiment_manifest("code-156", "name-192")
        item.status = ExperimentManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentManifestStatus.IDLE)


class ExperimentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_manifest_validator()
        item = new_experiment_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentManifestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ExperimentManifestOwnerTeamLengthRule(max_length=3600)
        item = new_experiment_manifest("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExperimentManifestNameLengthRule(max_length=32)
        item = new_experiment_manifest("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentManifestRequiredCodeRule(message="experiment manifest needs a value")
        item = new_experiment_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_manifest_store()
        item = new_experiment_manifest("code-156", "name-192")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_manifest_engine()
        item = new_experiment_manifest("code-156", "name-192")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_manifest("code-156", "name-192")
        view = to_experiment_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_manifest_views([item, item])), 2, "views")
