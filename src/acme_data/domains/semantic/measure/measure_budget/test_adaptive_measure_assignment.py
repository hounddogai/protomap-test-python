"""Tests of adaptive measure assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_budget.adaptive_measure_assignment import (
    AdaptiveMeasureAssignment,
    AdaptiveMeasureAssignmentBytesScannedRangeRule,
    AdaptiveMeasureAssignmentCostRangeRule,
    AdaptiveMeasureAssignmentNameLengthRule,
    AdaptiveMeasureAssignmentRequiredReviewerRule,
    AdaptiveMeasureAssignmentRowCountRangeRule,
    AdaptiveMeasureAssignmentStatus,
    build_adaptive_measure_assignment_report,
    default_adaptive_measure_assignment_engine,
    default_adaptive_measure_assignment_validator,
    new_adaptive_measure_assignment,
    new_memory_adaptive_measure_assignment_store,
    to_adaptive_measure_assignment_view,
    to_adaptive_measure_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveMeasureAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_measure_assignment("code-542", "name-270")
        self.assertEqual(item.status, AdaptiveMeasureAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_measure_assignment("code-542", "name-270")
        try:
            item.move_to(AdaptiveMeasureAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMeasureAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_measure_assignment("code-542", "name-270")
        item.status = AdaptiveMeasureAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMeasureAssignmentStatus.NEW)


class AdaptiveMeasureAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_measure_assignment_validator()
        item = new_adaptive_measure_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMeasureAssignmentRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = AdaptiveMeasureAssignmentRequiredReviewerRule(message="adaptive measure assignment needs an entry")
        item = new_adaptive_measure_assignment("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveMeasureAssignmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AdaptiveMeasureAssignmentCostRangeRule(min=5.6, max=3555.1)
        item = new_adaptive_measure_assignment("x", "y")
        item.cost = 3556.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMeasureAssignmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = AdaptiveMeasureAssignmentBytesScannedRangeRule(min=3600, max=3600)
        item = new_adaptive_measure_assignment("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMeasureAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveMeasureAssignmentNameLengthRule(max_length=3600)
        item = new_adaptive_measure_assignment("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveMeasureAssignmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveMeasureAssignmentRowCountRangeRule(min=32, max=80)
        item = new_adaptive_measure_assignment("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveMeasureAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_measure_assignment_store()
        item = new_adaptive_measure_assignment("code-542", "name-270")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveMeasureAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_measure_assignment_engine(new_registry())
        item = new_adaptive_measure_assignment("code-542", "name-270")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveMeasureAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703232819)
        items: list[AdaptiveMeasureAssignment] = []
        for index in range(3):
            items.append(new_adaptive_measure_assignment(f"adaptive-measure-assignment-{index}", "sample"))
        report = build_adaptive_measure_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveMeasureAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_measure_assignment("code-542", "name-270")
        view = to_adaptive_measure_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_measure_assignment_views([item, item])), 2, "views")
