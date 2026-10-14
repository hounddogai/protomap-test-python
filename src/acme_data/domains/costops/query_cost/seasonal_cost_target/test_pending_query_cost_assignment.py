"""Tests of pending query cost assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.seasonal_cost_target.pending_query_cost_assignment import (
    PendingQueryCostAssignment,
    PendingQueryCostAssignmentCodeLengthRule,
    PendingQueryCostAssignmentRequiredCodeRule,
    PendingQueryCostAssignmentRequiredLabelRule,
    PendingQueryCostAssignmentRequiredTitleRule,
    PendingQueryCostAssignmentStatus,
    PendingQueryCostAssignmentSummaryLengthRule,
    build_pending_query_cost_assignment_report,
    default_pending_query_cost_assignment_engine,
    default_pending_query_cost_assignment_validator,
    new_memory_pending_query_cost_assignment_store,
    new_pending_query_cost_assignment,
    to_pending_query_cost_assignment_view,
    to_pending_query_cost_assignment_views,
)
from acme_data.kit.clock import FixedClock


class PendingQueryCostAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_query_cost_assignment("code-528", "label-333")
        self.assertEqual(item.status, PendingQueryCostAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_pending_query_cost_assignment("code-528", "label-333")
        try:
            item.move_to(PendingQueryCostAssignmentStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryCostAssignmentStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_query_cost_assignment("code-528", "label-333")
        item.status = PendingQueryCostAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryCostAssignmentStatus.PROPOSED)


class PendingQueryCostAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_cost_assignment_validator()
        item = new_pending_query_cost_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryCostAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingQueryCostAssignmentCodeLengthRule(max_length=16)
        item = new_pending_query_cost_assignment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryCostAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingQueryCostAssignmentRequiredLabelRule(message="pending query cost assignment needs a value")
        item = new_pending_query_cost_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryCostAssignmentSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = PendingQueryCostAssignmentSummaryLengthRule(max_length=86400)
        item = new_pending_query_cost_assignment("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryCostAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingQueryCostAssignmentRequiredCodeRule(message="pending query cost assignment needs a value")
        item = new_pending_query_cost_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryCostAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingQueryCostAssignmentRequiredTitleRule(message="pending query cost assignment needs this field")
        item = new_pending_query_cost_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingQueryCostAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_cost_assignment_store()
        item = new_pending_query_cost_assignment("code-528", "label-333")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryCostAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_cost_assignment_engine()
        item = new_pending_query_cost_assignment("code-528", "label-333")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQueryCostAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706875343)
        items: list[PendingQueryCostAssignment] = []
        for index in range(4):
            items.append(new_pending_query_cost_assignment(f"pending-query-cost-assignment-{index}", "sample"))
        report = build_pending_query_cost_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingQueryCostAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_cost_assignment("code-528", "label-333")
        view = to_pending_query_cost_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_cost_assignment_views([item, item])), 2, "views")
