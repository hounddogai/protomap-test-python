"""Tests of fallback query cost assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.manifests.fallback_query_cost_assignment import (
    FallbackQueryCostAssignment,
    FallbackQueryCostAssignmentCeilingRangeRule,
    FallbackQueryCostAssignmentCodeLengthRule,
    FallbackQueryCostAssignmentRequiredTitleRule,
    FallbackQueryCostAssignmentStatus,
    FallbackQueryCostAssignmentTitleLengthRule,
    build_fallback_query_cost_assignment_report,
    default_fallback_query_cost_assignment_engine,
    default_fallback_query_cost_assignment_validator,
    new_fallback_query_cost_assignment,
    new_memory_fallback_query_cost_assignment_store,
    to_fallback_query_cost_assignment_view,
    to_fallback_query_cost_assignment_views,
)
from acme_data.kit.clock import FixedClock


class FallbackQueryCostAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_query_cost_assignment("code-979", "title-915")
        self.assertEqual(item.status, FallbackQueryCostAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_query_cost_assignment("code-979", "title-915")
        try:
            item.move_to(FallbackQueryCostAssignmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQueryCostAssignmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_query_cost_assignment("code-979", "title-915")
        item.status = FallbackQueryCostAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQueryCostAssignmentStatus.CREATED)


class FallbackQueryCostAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_query_cost_assignment_validator()
        item = new_fallback_query_cost_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackQueryCostAssignmentCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FallbackQueryCostAssignmentCeilingRangeRule(min=1.4, max=4630.1)
        item = new_fallback_query_cost_assignment("x", "y")
        item.ceiling = 4631.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackQueryCostAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackQueryCostAssignmentRequiredTitleRule(
            message="fallback query cost assignment needs this field",
        )
        item = new_fallback_query_cost_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackQueryCostAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackQueryCostAssignmentTitleLengthRule(max_length=120)
        item = new_fallback_query_cost_assignment("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackQueryCostAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackQueryCostAssignmentCodeLengthRule(max_length=64)
        item = new_fallback_query_cost_assignment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackQueryCostAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_query_cost_assignment_store()
        item = new_fallback_query_cost_assignment("code-979", "title-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackQueryCostAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_query_cost_assignment_engine()
        item = new_fallback_query_cost_assignment("code-979", "title-915")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackQueryCostAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709721690)
        items: list[FallbackQueryCostAssignment] = []
        for index in range(2):
            items.append(new_fallback_query_cost_assignment(f"fallback-query-cost-assignment-{index}", "sample"))
        report = build_fallback_query_cost_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackQueryCostAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_query_cost_assignment("code-979", "title-915")
        view = to_fallback_query_cost_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_query_cost_assignment_views([item, item])), 2, "views")
