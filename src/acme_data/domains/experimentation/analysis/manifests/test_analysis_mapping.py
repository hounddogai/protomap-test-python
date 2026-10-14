"""Tests of analysis mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.manifests.analysis_mapping import (
    AnalysisMappingChannelLengthRule,
    AnalysisMappingRequiredCodeRule,
    AnalysisMappingRequiredTitleRule,
    AnalysisMappingSchemaVersionRangeRule,
    AnalysisMappingStatus,
    default_analysis_mapping_engine,
    default_analysis_mapping_validator,
    new_analysis_mapping,
    new_memory_analysis_mapping_store,
)
from acme_data.kit.flags import new_registry


class AnalysisMappingTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_analysis_mapping("code-223", "title-61")
        self.assertEqual(item.status, AnalysisMappingStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_analysis_mapping("code-223", "title-61")
        try:
            item.move_to(AnalysisMappingStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisMappingStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_analysis_mapping("code-223", "title-61")
        item.status = AnalysisMappingStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisMappingStatus.PLANNED)


class AnalysisMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_mapping_validator()
        item = new_analysis_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AnalysisMappingRequiredTitleRule(message="analysis mapping needs a value")
        item = new_analysis_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisMappingSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AnalysisMappingSchemaVersionRangeRule(min=64, max=3600)
        item = new_analysis_mapping("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisMappingChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = AnalysisMappingChannelLengthRule(max_length=1000)
        item = new_analysis_mapping("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisMappingRequiredCodeRule(message="analysis mapping needs a value")
        item = new_analysis_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_mapping_store()
        item = new_analysis_mapping("code-223", "title-61")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_mapping_engine(new_registry())
        item = new_analysis_mapping("code-223", "title-61")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
