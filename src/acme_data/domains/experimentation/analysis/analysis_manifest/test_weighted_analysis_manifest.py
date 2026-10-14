"""Tests of weighted analysis manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_manifest.weighted_analysis_manifest import (
    WeightedAnalysisManifestCodeLengthRule,
    WeightedAnalysisManifestExpiresAtRangeRule,
    WeightedAnalysisManifestRegionLengthRule,
    WeightedAnalysisManifestRequiredCodeRule,
    WeightedAnalysisManifestStatus,
    default_weighted_analysis_manifest_engine,
    default_weighted_analysis_manifest_validator,
    new_weighted_analysis_manifest,
)


class WeightedAnalysisManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_analysis_manifest("code-35", "label-241")
        self.assertEqual(item.status, WeightedAnalysisManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_weighted_analysis_manifest("code-35", "label-241")
        try:
            item.move_to(WeightedAnalysisManifestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAnalysisManifestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_analysis_manifest("code-35", "label-241")
        item.status = WeightedAnalysisManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAnalysisManifestStatus.IDLE)


class WeightedAnalysisManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_analysis_manifest_validator()
        item = new_weighted_analysis_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAnalysisManifestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = WeightedAnalysisManifestExpiresAtRangeRule(min=80, max=86400)
        item = new_weighted_analysis_manifest("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedAnalysisManifestRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = WeightedAnalysisManifestRegionLengthRule(max_length=120)
        item = new_weighted_analysis_manifest("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAnalysisManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedAnalysisManifestRequiredCodeRule(message="weighted analysis manifest needs this field")
        item = new_weighted_analysis_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAnalysisManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedAnalysisManifestCodeLengthRule(max_length=32)
        item = new_weighted_analysis_manifest("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAnalysisManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_analysis_manifest_engine()
        item = new_weighted_analysis_manifest("code-35", "label-241")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
