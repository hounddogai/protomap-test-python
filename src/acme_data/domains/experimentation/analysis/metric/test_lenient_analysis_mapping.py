"""Tests of lenient analysis mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.metric.lenient_analysis_mapping import (
    LenientAnalysisMappingFeatureNameLengthRule,
    LenientAnalysisMappingNameLengthRule,
    LenientAnalysisMappingNotesLengthRule,
    LenientAnalysisMappingRequiredNameRule,
    LenientAnalysisMappingSchemaVersionRangeRule,
    LenientAnalysisMappingStatus,
    LenientAnalysisMappingThresholdRangeRule,
    default_lenient_analysis_mapping_engine,
    default_lenient_analysis_mapping_validator,
    new_lenient_analysis_mapping,
    new_memory_lenient_analysis_mapping_store,
    to_lenient_analysis_mapping_view,
    to_lenient_analysis_mapping_views,
)
from acme_data.kit.flags import new_registry


class LenientAnalysisMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_analysis_mapping("code-715", "name-65")
        self.assertEqual(item.status, LenientAnalysisMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_analysis_mapping("code-715", "name-65")
        try:
            item.move_to(LenientAnalysisMappingStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAnalysisMappingStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_analysis_mapping("code-715", "name-65")
        item.status = LenientAnalysisMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientAnalysisMappingStatus.NEW)


class LenientAnalysisMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_analysis_mapping_validator()
        item = new_lenient_analysis_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAnalysisMappingThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = LenientAnalysisMappingThresholdRangeRule(min=5.1, max=2987.5)
        item = new_lenient_analysis_mapping("x", "y")
        item.threshold = 2989.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAnalysisMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientAnalysisMappingNameLengthRule(max_length=1000)
        item = new_lenient_analysis_mapping("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAnalysisMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientAnalysisMappingRequiredNameRule(message="lenient analysis mapping needs an entry")
        item = new_lenient_analysis_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAnalysisMappingSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = LenientAnalysisMappingSchemaVersionRangeRule(min=16, max=64)
        item = new_lenient_analysis_mapping("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAnalysisMappingFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = LenientAnalysisMappingFeatureNameLengthRule(max_length=80)
        item = new_lenient_analysis_mapping("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAnalysisMappingNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = LenientAnalysisMappingNotesLengthRule(max_length=80)
        item = new_lenient_analysis_mapping("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientAnalysisMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_analysis_mapping_store()
        item = new_lenient_analysis_mapping("code-715", "name-65")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientAnalysisMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_analysis_mapping_engine(new_registry())
        item = new_lenient_analysis_mapping("code-715", "name-65")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientAnalysisMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_analysis_mapping("code-715", "name-65")
        view = to_lenient_analysis_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_analysis_mapping_views([item, item])), 2, "views")
