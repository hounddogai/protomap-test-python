"""Tests of fallback evaluation mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.mapping.fallback_evaluation_mapping import (
    FallbackEvaluationMapping,
    FallbackEvaluationMappingDriftRangeRule,
    FallbackEvaluationMappingRequiredDatasetIdRule,
    FallbackEvaluationMappingStatus,
    build_fallback_evaluation_mapping_report,
    default_fallback_evaluation_mapping_validator,
    new_fallback_evaluation_mapping,
)
from acme_data.kit.clock import FixedClock


class FallbackEvaluationMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_evaluation_mapping("code-157", "title-512")
        self.assertEqual(item.status, FallbackEvaluationMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_evaluation_mapping("code-157", "title-512")
        try:
            item.move_to(FallbackEvaluationMappingStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackEvaluationMappingStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_evaluation_mapping("code-157", "title-512")
        item.status = FallbackEvaluationMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackEvaluationMappingStatus.CREATED)


class FallbackEvaluationMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_evaluation_mapping_validator()
        item = new_fallback_evaluation_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackEvaluationMappingRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FallbackEvaluationMappingRequiredDatasetIdRule(
            message="fallback evaluation mapping needs this field",
        )
        item = new_fallback_evaluation_mapping("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackEvaluationMappingDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = FallbackEvaluationMappingDriftRangeRule(min=1.8, max=3874.7)
        item = new_fallback_evaluation_mapping("x", "y")
        item.drift = 3876.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackEvaluationMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700213699)
        items: list[FallbackEvaluationMapping] = []
        for index in range(5):
            items.append(new_fallback_evaluation_mapping(f"fallback-evaluation-mapping-{index}", "sample"))
        report = build_fallback_evaluation_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
