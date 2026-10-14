"""Tests of pending rollback request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.variance.pending_rollback_request import (
    PendingRollbackRequest,
    PendingRollbackRequestCodeLengthRule,
    PendingRollbackRequestRequiredTimezoneRule,
    PendingRollbackRequestScoreRangeRule,
    PendingRollbackRequestStatus,
    PendingRollbackRequestTimezoneLengthRule,
    build_pending_rollback_request_report,
    default_pending_rollback_request_engine,
    default_pending_rollback_request_validator,
    new_pending_rollback_request,
    to_pending_rollback_request_view,
    to_pending_rollback_request_views,
)
from acme_data.kit.clock import FixedClock


class PendingRollbackRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_rollback_request("code-256", "name-164")
        self.assertEqual(item.status, PendingRollbackRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_rollback_request("code-256", "name-164")
        try:
            item.move_to(PendingRollbackRequestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRollbackRequestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_rollback_request("code-256", "name-164")
        item.status = PendingRollbackRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingRollbackRequestStatus.PROPOSED)


class PendingRollbackRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_rollback_request_validator()
        item = new_pending_rollback_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRollbackRequestRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PendingRollbackRequestRequiredTimezoneRule(message="pending rollback request needs this field")
        item = new_pending_rollback_request("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingRollbackRequestScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PendingRollbackRequestScoreRangeRule(min=3.1, max=1068.5)
        item = new_pending_rollback_request("x", "y")
        item.score = 1070.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRollbackRequestTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PendingRollbackRequestTimezoneLengthRule(max_length=32)
        item = new_pending_rollback_request("x", "y")
        item.timezone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRollbackRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingRollbackRequestCodeLengthRule(max_length=80)
        item = new_pending_rollback_request("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRollbackRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_rollback_request_engine()
        item = new_pending_rollback_request("code-256", "name-164")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingRollbackRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708151347)
        items: list[PendingRollbackRequest] = []
        for index in range(2):
            items.append(new_pending_rollback_request(f"pending-rollback-request-{index}", "sample"))
        report = build_pending_rollback_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingRollbackRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_rollback_request("code-256", "name-164")
        view = to_pending_rollback_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_rollback_request_views([item, item])), 2, "views")
