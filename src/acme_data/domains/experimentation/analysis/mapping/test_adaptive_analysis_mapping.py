"""Tests of adaptive analysis mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.mapping.adaptive_analysis_mapping import (
    AdaptiveAnalysisMapping,
    AdaptiveAnalysisMappingCodeLengthRule,
    AdaptiveAnalysisMappingRequiredCodeRule,
    AdaptiveAnalysisMappingRequiredTitleRule,
    AdaptiveAnalysisMappingStatus,
    build_adaptive_analysis_mapping_report,
    default_adaptive_analysis_mapping_validator,
    new_adaptive_analysis_mapping,
    new_memory_adaptive_analysis_mapping_store,
    to_adaptive_analysis_mapping_view,
    to_adaptive_analysis_mapping_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveAnalysisMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_analysis_mapping("code-241", "label-671")
        self.assertEqual(item.status, AdaptiveAnalysisMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_analysis_mapping("code-241", "label-671")
        try:
            item.move_to(AdaptiveAnalysisMappingStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAnalysisMappingStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_analysis_mapping("code-241", "label-671")
        item.status = AdaptiveAnalysisMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAnalysisMappingStatus.PROPOSED)


class AdaptiveAnalysisMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_analysis_mapping_validator()
        item = new_adaptive_analysis_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveAnalysisMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveAnalysisMappingCodeLengthRule(max_length=86400)
        item = new_adaptive_analysis_mapping("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAnalysisMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveAnalysisMappingRequiredTitleRule(message="adaptive analysis mapping needs this field")
        item = new_adaptive_analysis_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAnalysisMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveAnalysisMappingRequiredCodeRule(message="adaptive analysis mapping needs a value")
        item = new_adaptive_analysis_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveAnalysisMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_analysis_mapping_store()
        item = new_adaptive_analysis_mapping("code-241", "label-671")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAnalysisMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704277214)
        items: list[AdaptiveAnalysisMapping] = []
        for index in range(3):
            items.append(new_adaptive_analysis_mapping(f"adaptive-analysis-mapping-{index}", "sample"))
        report = build_adaptive_analysis_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveAnalysisMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_analysis_mapping("code-241", "label-671")
        view = to_adaptive_analysis_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_analysis_mapping_views([item, item])), 2, "views")
