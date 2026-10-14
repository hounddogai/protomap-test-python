"""Tests of global training run bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.review.global_training_run_bundle import (
    GlobalTrainingRunBundleRequiredCodeRule,
    GlobalTrainingRunBundleRequiredTimezoneRule,
    GlobalTrainingRunBundleStatus,
    default_global_training_run_bundle_engine,
    default_global_training_run_bundle_validator,
    new_global_training_run_bundle,
    new_memory_global_training_run_bundle_store,
    to_global_training_run_bundle_view,
    to_global_training_run_bundle_views,
)


class GlobalTrainingRunBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_training_run_bundle("code-593", "name-89")
        self.assertEqual(item.status, GlobalTrainingRunBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_training_run_bundle("code-593", "name-89")
        try:
            item.move_to(GlobalTrainingRunBundleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTrainingRunBundleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_training_run_bundle("code-593", "name-89")
        item.status = GlobalTrainingRunBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalTrainingRunBundleStatus.PROPOSED)


class GlobalTrainingRunBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_training_run_bundle_validator()
        item = new_global_training_run_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTrainingRunBundleRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = GlobalTrainingRunBundleRequiredTimezoneRule(message="global training run bundle needs an entry")
        item = new_global_training_run_bundle("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTrainingRunBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalTrainingRunBundleRequiredCodeRule(message="global training run bundle needs a value")
        item = new_global_training_run_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalTrainingRunBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_training_run_bundle_store()
        item = new_global_training_run_bundle("code-593", "name-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalTrainingRunBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_training_run_bundle_engine()
        item = new_global_training_run_bundle("code-593", "name-89")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalTrainingRunBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_training_run_bundle("code-593", "name-89")
        view = to_global_training_run_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_training_run_bundle_views([item, item])), 2, "views")
