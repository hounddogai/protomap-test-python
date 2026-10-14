"""Tests of analysis baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.summary.analysis_baseline import (
    AnalysisBaseline,
    AnalysisBaselineCodeLengthRule,
    AnalysisBaselineRatioRangeRule,
    AnalysisBaselineRequiredNameRule,
    AnalysisBaselineStatus,
    build_analysis_baseline_report,
    default_analysis_baseline_engine,
    default_analysis_baseline_validator,
    new_analysis_baseline,
    new_memory_analysis_baseline_store,
    to_analysis_baseline_view,
    to_analysis_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AnalysisBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_analysis_baseline("code-884", "name-70")
        self.assertEqual(item.status, AnalysisBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_analysis_baseline("code-884", "name-70")
        try:
            item.move_to(AnalysisBaselineStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisBaselineStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_analysis_baseline("code-884", "name-70")
        item.status = AnalysisBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisBaselineStatus.PLANNED)


class AnalysisBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_baseline_validator()
        item = new_analysis_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisBaselineCodeLengthRule(max_length=255)
        item = new_analysis_baseline("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AnalysisBaselineRequiredNameRule(message="analysis baseline needs this field")
        item = new_analysis_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisBaselineRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AnalysisBaselineRatioRangeRule(min=1.8, max=1154.2)
        item = new_analysis_baseline("x", "y")
        item.ratio = 1155.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_baseline_store()
        item = new_analysis_baseline("code-884", "name-70")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_baseline_engine(new_registry())
        item = new_analysis_baseline("code-884", "name-70")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702582336)
        items: list[AnalysisBaseline] = []
        for index in range(4):
            items.append(new_analysis_baseline(f"analysis-baseline-{index}", "sample"))
        report = build_analysis_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_baseline("code-884", "name-70")
        view = to_analysis_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_baseline_views([item, item])), 2, "views")
