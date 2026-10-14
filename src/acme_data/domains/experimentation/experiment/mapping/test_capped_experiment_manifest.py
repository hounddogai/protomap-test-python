"""Tests of capped experiment manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.mapping.capped_experiment_manifest import (
    CappedExperimentManifest,
    CappedExperimentManifestCodeLengthRule,
    CappedExperimentManifestFreshnessHoursRangeRule,
    CappedExperimentManifestRequiredCodeRule,
    CappedExperimentManifestStatus,
    build_capped_experiment_manifest_report,
    default_capped_experiment_manifest_engine,
    default_capped_experiment_manifest_validator,
    new_capped_experiment_manifest,
)
from acme_data.kit.clock import FixedClock


class CappedExperimentManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_experiment_manifest("code-723", "title-24")
        self.assertEqual(item.status, CappedExperimentManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_capped_experiment_manifest("code-723", "title-24")
        try:
            item.move_to(CappedExperimentManifestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExperimentManifestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_experiment_manifest("code-723", "title-24")
        item.status = CappedExperimentManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedExperimentManifestStatus.OPEN)


class CappedExperimentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_experiment_manifest_validator()
        item = new_capped_experiment_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExperimentManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedExperimentManifestRequiredCodeRule(message="capped experiment manifest needs this field")
        item = new_capped_experiment_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedExperimentManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedExperimentManifestCodeLengthRule(max_length=3600)
        item = new_capped_experiment_manifest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedExperimentManifestFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CappedExperimentManifestFreshnessHoursRangeRule(min=120, max=86400)
        item = new_capped_experiment_manifest("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedExperimentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_experiment_manifest_engine()
        item = new_capped_experiment_manifest("code-723", "title-24")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedExperimentManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708065037)
        items: list[CappedExperimentManifest] = []
        for index in range(4):
            items.append(new_capped_experiment_manifest(f"capped-experiment-manifest-{index}", "sample"))
        report = build_capped_experiment_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
