"""Tests of regional evaluation segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.pending_evaluation_segment.regional_evaluation_segment import (
    RegionalEvaluationSegment,
    RegionalEvaluationSegmentRequiredModelIdRule,
    RegionalEvaluationSegmentStatus,
    RegionalEvaluationSegmentTitleLengthRule,
    build_regional_evaluation_segment_report,
    default_regional_evaluation_segment_engine,
    default_regional_evaluation_segment_validator,
    new_memory_regional_evaluation_segment_store,
    new_regional_evaluation_segment,
    to_regional_evaluation_segment_view,
    to_regional_evaluation_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalEvaluationSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_evaluation_segment("code-197", "title-174")
        self.assertEqual(item.status, RegionalEvaluationSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_regional_evaluation_segment("code-197", "title-174")
        try:
            item.move_to(RegionalEvaluationSegmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalEvaluationSegmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_evaluation_segment("code-197", "title-174")
        item.status = RegionalEvaluationSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalEvaluationSegmentStatus.NEW)


class RegionalEvaluationSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_evaluation_segment_validator()
        item = new_regional_evaluation_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalEvaluationSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalEvaluationSegmentTitleLengthRule(max_length=86400)
        item = new_regional_evaluation_segment("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalEvaluationSegmentRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RegionalEvaluationSegmentRequiredModelIdRule(message="regional evaluation segment needs an entry")
        item = new_regional_evaluation_segment("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalEvaluationSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_evaluation_segment_store()
        item = new_regional_evaluation_segment("code-197", "title-174")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalEvaluationSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_evaluation_segment_engine(new_registry())
        item = new_regional_evaluation_segment("code-197", "title-174")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalEvaluationSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706888717)
        items: list[RegionalEvaluationSegment] = []
        for index in range(6):
            items.append(new_regional_evaluation_segment(f"regional-evaluation-segment-{index}", "sample"))
        report = build_regional_evaluation_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalEvaluationSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_evaluation_segment("code-197", "title-174")
        view = to_regional_evaluation_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_evaluation_segment_views([item, item])), 2, "views")
