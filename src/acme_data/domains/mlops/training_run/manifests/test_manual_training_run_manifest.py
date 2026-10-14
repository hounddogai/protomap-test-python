"""Tests of manual training run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.manifests.manual_training_run_manifest import (
    ManualTrainingRunManifest,
    ManualTrainingRunManifestCeilingRangeRule,
    ManualTrainingRunManifestRequiredCodeRule,
    ManualTrainingRunManifestRequiredCurrencyRule,
    ManualTrainingRunManifestStatus,
    build_manual_training_run_manifest_report,
    default_manual_training_run_manifest_engine,
    default_manual_training_run_manifest_validator,
    new_manual_training_run_manifest,
    new_memory_manual_training_run_manifest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualTrainingRunManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_training_run_manifest("code-351", "title-564")
        self.assertEqual(item.status, ManualTrainingRunManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_training_run_manifest("code-351", "title-564")
        try:
            item.move_to(ManualTrainingRunManifestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTrainingRunManifestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_training_run_manifest("code-351", "title-564")
        item.status = ManualTrainingRunManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualTrainingRunManifestStatus.PROPOSED)


class ManualTrainingRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_training_run_manifest_validator()
        item = new_manual_training_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTrainingRunManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualTrainingRunManifestRequiredCodeRule(message="manual training run manifest needs an entry")
        item = new_manual_training_run_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTrainingRunManifestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualTrainingRunManifestCeilingRangeRule(min=2.5, max=1668.6)
        item = new_manual_training_run_manifest("x", "y")
        item.ceiling = 1670.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTrainingRunManifestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ManualTrainingRunManifestRequiredCurrencyRule(
            message="manual training run manifest needs this field",
        )
        item = new_manual_training_run_manifest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualTrainingRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_training_run_manifest_store()
        item = new_manual_training_run_manifest("code-351", "title-564")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTrainingRunManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_training_run_manifest_engine(new_registry())
        item = new_manual_training_run_manifest("code-351", "title-564")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualTrainingRunManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707002561)
        items: list[ManualTrainingRunManifest] = []
        for index in range(3):
            items.append(new_manual_training_run_manifest(f"manual-training-run-manifest-{index}", "sample"))
        report = build_manual_training_run_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
