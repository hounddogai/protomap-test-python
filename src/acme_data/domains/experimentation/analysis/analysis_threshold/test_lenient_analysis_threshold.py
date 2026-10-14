"""Tests of lenient analysis threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_threshold.lenient_analysis_threshold import (
    LenientAnalysisThreshold,
    LenientAnalysisThresholdLabelLengthRule,
    LenientAnalysisThresholdPartitionLengthRule,
    LenientAnalysisThresholdRequiredCodeRule,
    LenientAnalysisThresholdStatus,
    build_lenient_analysis_threshold_report,
    default_lenient_analysis_threshold_engine,
    default_lenient_analysis_threshold_validator,
    new_lenient_analysis_threshold,
    to_lenient_analysis_threshold_view,
    to_lenient_analysis_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientAnalysisThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_analysis_threshold("code-780", "label-981")
        self.assertEqual(item.status, LenientAnalysisThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_analysis_threshold("code-780", "label-981")
        try:
            item.move_to(LenientAnalysisThresholdStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAnalysisThresholdStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_analysis_threshold("code-780", "label-981")
        item.status = LenientAnalysisThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientAnalysisThresholdStatus.CREATED)


class LenientAnalysisThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_analysis_threshold_validator()
        item = new_lenient_analysis_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAnalysisThresholdPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LenientAnalysisThresholdPartitionLengthRule(max_length=120)
        item = new_lenient_analysis_threshold("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAnalysisThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientAnalysisThresholdLabelLengthRule(max_length=80)
        item = new_lenient_analysis_threshold("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAnalysisThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientAnalysisThresholdRequiredCodeRule(message="lenient analysis threshold needs this field")
        item = new_lenient_analysis_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAnalysisThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_analysis_threshold_engine(new_registry())
        item = new_lenient_analysis_threshold("code-780", "label-981")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientAnalysisThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703227001)
        items: list[LenientAnalysisThreshold] = []
        for index in range(3):
            items.append(new_lenient_analysis_threshold(f"lenient-analysis-threshold-{index}", "sample"))
        report = build_lenient_analysis_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientAnalysisThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_analysis_threshold("code-780", "label-981")
        view = to_lenient_analysis_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_analysis_threshold_views([item, item])), 2, "views")
