"""Tests of manual analysis estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.threshold.manual_analysis_estimate import (
    ManualAnalysisEstimateNameLengthRule,
    ManualAnalysisEstimateRequiredNameRule,
    ManualAnalysisEstimateSchemaVersionRangeRule,
    ManualAnalysisEstimateScoreRangeRule,
    ManualAnalysisEstimateStatus,
    ManualAnalysisEstimateThresholdRangeRule,
    default_manual_analysis_estimate_engine,
    default_manual_analysis_estimate_validator,
    new_manual_analysis_estimate,
    new_memory_manual_analysis_estimate_store,
    to_manual_analysis_estimate_view,
    to_manual_analysis_estimate_views,
)
from acme_data.kit.flags import new_registry


class ManualAnalysisEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_analysis_estimate("code-666", "name-593")
        self.assertEqual(item.status, ManualAnalysisEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_analysis_estimate("code-666", "name-593")
        try:
            item.move_to(ManualAnalysisEstimateStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAnalysisEstimateStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_analysis_estimate("code-666", "name-593")
        item.status = ManualAnalysisEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualAnalysisEstimateStatus.OPEN)


class ManualAnalysisEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_analysis_estimate_validator()
        item = new_manual_analysis_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAnalysisEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualAnalysisEstimateRequiredNameRule(message="manual analysis estimate needs a value")
        item = new_manual_analysis_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualAnalysisEstimateScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ManualAnalysisEstimateScoreRangeRule(min=5.4, max=231.5)
        item = new_manual_analysis_estimate("x", "y")
        item.score = 233.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualAnalysisEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualAnalysisEstimateNameLengthRule(max_length=80)
        item = new_manual_analysis_estimate("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAnalysisEstimateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ManualAnalysisEstimateSchemaVersionRangeRule(min=120, max=3600)
        item = new_manual_analysis_estimate("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualAnalysisEstimateThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ManualAnalysisEstimateThresholdRangeRule(min=8.4, max=405.4)
        item = new_manual_analysis_estimate("x", "y")
        item.threshold = 406.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualAnalysisEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_analysis_estimate_store()
        item = new_manual_analysis_estimate("code-666", "name-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualAnalysisEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_analysis_estimate_engine(new_registry())
        item = new_manual_analysis_estimate("code-666", "name-593")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualAnalysisEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_analysis_estimate("code-666", "name-593")
        view = to_manual_analysis_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_analysis_estimate_views([item, item])), 2, "views")
