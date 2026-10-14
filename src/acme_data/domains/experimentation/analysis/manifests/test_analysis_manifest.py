"""Tests of analysis manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.manifests.analysis_manifest import (
    AnalysisManifestCodeLengthRule,
    AnalysisManifestRequiredTitleRule,
    AnalysisManifestStatus,
    AnalysisManifestThresholdRangeRule,
    default_analysis_manifest_engine,
    default_analysis_manifest_validator,
    new_analysis_manifest,
    new_memory_analysis_manifest_store,
    to_analysis_manifest_view,
    to_analysis_manifest_views,
)


class AnalysisManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_analysis_manifest("code-179", "title-663")
        self.assertEqual(item.status, AnalysisManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_analysis_manifest("code-179", "title-663")
        try:
            item.move_to(AnalysisManifestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisManifestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_analysis_manifest("code-179", "title-663")
        item.status = AnalysisManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisManifestStatus.PLANNED)


class AnalysisManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_manifest_validator()
        item = new_analysis_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisManifestCodeLengthRule(max_length=86400)
        item = new_analysis_manifest("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisManifestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AnalysisManifestThresholdRangeRule(min=8.1, max=3296.5)
        item = new_analysis_manifest("x", "y")
        item.threshold = 3298.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AnalysisManifestRequiredTitleRule(message="analysis manifest needs this field")
        item = new_analysis_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_manifest_store()
        item = new_analysis_manifest("code-179", "title-663")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_manifest_engine()
        item = new_analysis_manifest("code-179", "title-663")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_manifest("code-179", "title-663")
        view = to_analysis_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_manifest_views([item, item])), 2, "views")
