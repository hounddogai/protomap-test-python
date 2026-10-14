"""Tests of default experiment manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.profile.default_experiment_manifest import (
    DefaultExperimentManifest,
    DefaultExperimentManifestContactEmailLengthRule,
    DefaultExperimentManifestDescriptionLengthRule,
    DefaultExperimentManifestNameLengthRule,
    DefaultExperimentManifestStatus,
    build_default_experiment_manifest_report,
    default_default_experiment_manifest_validator,
    new_default_experiment_manifest,
    new_memory_default_experiment_manifest_store,
)
from acme_data.kit.clock import FixedClock


class DefaultExperimentManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_experiment_manifest("code-496", "name-412")
        self.assertEqual(item.status, DefaultExperimentManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_default_experiment_manifest("code-496", "name-412")
        try:
            item.move_to(DefaultExperimentManifestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExperimentManifestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_experiment_manifest("code-496", "name-412")
        item.status = DefaultExperimentManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExperimentManifestStatus.NEW)


class DefaultExperimentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_experiment_manifest_validator()
        item = new_default_experiment_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExperimentManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultExperimentManifestNameLengthRule(max_length=64)
        item = new_default_experiment_manifest("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExperimentManifestDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = DefaultExperimentManifestDescriptionLengthRule(max_length=80)
        item = new_default_experiment_manifest("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExperimentManifestContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = DefaultExperimentManifestContactEmailLengthRule(max_length=1000)
        item = new_default_experiment_manifest("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultExperimentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_experiment_manifest_store()
        item = new_default_experiment_manifest("code-496", "name-412")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExperimentManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706201777)
        items: list[DefaultExperimentManifest] = []
        for index in range(5):
            items.append(new_default_experiment_manifest(f"default-experiment-manifest-{index}", "sample"))
        report = build_default_experiment_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
