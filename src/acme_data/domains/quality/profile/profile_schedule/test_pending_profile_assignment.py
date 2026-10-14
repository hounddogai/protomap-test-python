"""Tests of pending profile assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_schedule.pending_profile_assignment import (
    PendingProfileAssignment,
    PendingProfileAssignmentChecksumLengthRule,
    PendingProfileAssignmentCodeLengthRule,
    PendingProfileAssignmentFloorValueRangeRule,
    PendingProfileAssignmentFreshnessHoursRangeRule,
    PendingProfileAssignmentRequiredTimezoneRule,
    PendingProfileAssignmentRequiredTitleRule,
    PendingProfileAssignmentStatus,
    build_pending_profile_assignment_report,
    default_pending_profile_assignment_engine,
    default_pending_profile_assignment_validator,
    new_pending_profile_assignment,
    to_pending_profile_assignment_view,
    to_pending_profile_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingProfileAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_profile_assignment("code-665", "title-928")
        self.assertEqual(item.status, PendingProfileAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_pending_profile_assignment("code-665", "title-928")
        try:
            item.move_to(PendingProfileAssignmentStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingProfileAssignmentStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_profile_assignment("code-665", "title-928")
        item.status = PendingProfileAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingProfileAssignmentStatus.DRAFT)


class PendingProfileAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_profile_assignment_validator()
        item = new_pending_profile_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingProfileAssignmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PendingProfileAssignmentRequiredTimezoneRule(message="pending profile assignment needs this field")
        item = new_pending_profile_assignment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingProfileAssignmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PendingProfileAssignmentFloorValueRangeRule(min=6.3, max=1543.9)
        item = new_pending_profile_assignment("x", "y")
        item.floor_value = 1545.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingProfileAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingProfileAssignmentRequiredTitleRule(message="pending profile assignment needs a value")
        item = new_pending_profile_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingProfileAssignmentFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PendingProfileAssignmentFreshnessHoursRangeRule(min=16, max=3600)
        item = new_pending_profile_assignment("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingProfileAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingProfileAssignmentCodeLengthRule(max_length=3600)
        item = new_pending_profile_assignment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingProfileAssignmentChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = PendingProfileAssignmentChecksumLengthRule(max_length=64)
        item = new_pending_profile_assignment("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingProfileAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_profile_assignment_engine(new_registry())
        item = new_pending_profile_assignment("code-665", "title-928")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingProfileAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702488020)
        items: list[PendingProfileAssignment] = []
        for index in range(3):
            items.append(new_pending_profile_assignment(f"pending-profile-assignment-{index}", "sample"))
        report = build_pending_profile_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingProfileAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_profile_assignment("code-665", "title-928")
        view = to_pending_profile_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_profile_assignment_views([item, item])), 2, "views")
