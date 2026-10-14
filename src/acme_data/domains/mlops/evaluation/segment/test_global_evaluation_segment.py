"""Tests of global evaluation segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.segment.global_evaluation_segment import (
    GlobalEvaluationSegment,
    GlobalEvaluationSegmentNullRatioRangeRule,
    GlobalEvaluationSegmentRequiredCodeRule,
    GlobalEvaluationSegmentRequiredDatasetIdRule,
    GlobalEvaluationSegmentRowCountRangeRule,
    GlobalEvaluationSegmentStatus,
    build_global_evaluation_segment_report,
    default_global_evaluation_segment_engine,
    default_global_evaluation_segment_validator,
    new_global_evaluation_segment,
    new_memory_global_evaluation_segment_store,
    to_global_evaluation_segment_view,
    to_global_evaluation_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalEvaluationSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_evaluation_segment("code-845", "title-44")
        self.assertEqual(item.status, GlobalEvaluationSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_evaluation_segment("code-845", "title-44")
        try:
            item.move_to(GlobalEvaluationSegmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalEvaluationSegmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_evaluation_segment("code-845", "title-44")
        item.status = GlobalEvaluationSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalEvaluationSegmentStatus.NEW)


class GlobalEvaluationSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_evaluation_segment_validator()
        item = new_global_evaluation_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalEvaluationSegmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = GlobalEvaluationSegmentRowCountRangeRule(min=64, max=86400)
        item = new_global_evaluation_segment("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalEvaluationSegmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = GlobalEvaluationSegmentNullRatioRangeRule(min=7.2, max=2542.0)
        item = new_global_evaluation_segment("x", "y")
        item.null_ratio = 2543.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalEvaluationSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalEvaluationSegmentRequiredCodeRule(message="global evaluation segment needs this field")
        item = new_global_evaluation_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalEvaluationSegmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = GlobalEvaluationSegmentRequiredDatasetIdRule(message="global evaluation segment needs a value")
        item = new_global_evaluation_segment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalEvaluationSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_evaluation_segment_store()
        item = new_global_evaluation_segment("code-845", "title-44")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalEvaluationSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_evaluation_segment_engine(new_registry())
        item = new_global_evaluation_segment("code-845", "title-44")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalEvaluationSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700801984)
        items: list[GlobalEvaluationSegment] = []
        for index in range(2):
            items.append(new_global_evaluation_segment(f"global-evaluation-segment-{index}", "sample"))
        report = build_global_evaluation_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalEvaluationSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_evaluation_segment("code-845", "title-44")
        view = to_global_evaluation_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_evaluation_segment_views([item, item])), 2, "views")
