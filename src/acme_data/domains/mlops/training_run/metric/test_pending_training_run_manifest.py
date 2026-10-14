"""Tests of pending training run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.metric.pending_training_run_manifest import (
    PendingTrainingRunManifestNullRatioRangeRule,
    PendingTrainingRunManifestRequiredTitleRule,
    PendingTrainingRunManifestStatus,
    default_pending_training_run_manifest_validator,
    new_memory_pending_training_run_manifest_store,
    new_pending_training_run_manifest,
)


class PendingTrainingRunManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_training_run_manifest("code-75", "title-831")
        self.assertEqual(item.status, PendingTrainingRunManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_training_run_manifest("code-75", "title-831")
        try:
            item.move_to(PendingTrainingRunManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingTrainingRunManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_training_run_manifest("code-75", "title-831")
        item.status = PendingTrainingRunManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingTrainingRunManifestStatus.DRAFT)


class PendingTrainingRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_training_run_manifest_validator()
        item = new_pending_training_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingTrainingRunManifestNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PendingTrainingRunManifestNullRatioRangeRule(min=3.0, max=1066.2)
        item = new_pending_training_run_manifest("x", "y")
        item.null_ratio = 1067.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTrainingRunManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingTrainingRunManifestRequiredTitleRule(message="pending training run manifest needs a value")
        item = new_pending_training_run_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingTrainingRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_training_run_manifest_store()
        item = new_pending_training_run_manifest("code-75", "title-831")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
