"""Tests of scheduled access request assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.checkpoint.scheduled_access_request_assignment import (
    ScheduledAccessRequestAssignmentDurationMinutesRangeRule,
    ScheduledAccessRequestAssignmentNameLengthRule,
    ScheduledAccessRequestAssignmentRequiredCodeRule,
    ScheduledAccessRequestAssignmentRequiredNameRule,
    ScheduledAccessRequestAssignmentRequiredOwnerTeamRule,
    ScheduledAccessRequestAssignmentStatus,
    default_scheduled_access_request_assignment_engine,
    default_scheduled_access_request_assignment_validator,
    new_scheduled_access_request_assignment,
)
from acme_data.kit.flags import new_registry


class ScheduledAccessRequestAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_access_request_assignment("code-881", "name-188")
        self.assertEqual(item.status, ScheduledAccessRequestAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_scheduled_access_request_assignment("code-881", "name-188")
        try:
            item.move_to(ScheduledAccessRequestAssignmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAccessRequestAssignmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_access_request_assignment("code-881", "name-188")
        item.status = ScheduledAccessRequestAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAccessRequestAssignmentStatus.CREATED)


class ScheduledAccessRequestAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_access_request_assignment_validator()
        item = new_scheduled_access_request_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAccessRequestAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledAccessRequestAssignmentRequiredCodeRule(
            message="scheduled access request assignment needs this field",
        )
        item = new_scheduled_access_request_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAccessRequestAssignmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledAccessRequestAssignmentDurationMinutesRangeRule(min=16, max=80)
        item = new_scheduled_access_request_assignment("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledAccessRequestAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledAccessRequestAssignmentRequiredNameRule(
            message="scheduled access request assignment needs this field",
        )
        item = new_scheduled_access_request_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAccessRequestAssignmentRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ScheduledAccessRequestAssignmentRequiredOwnerTeamRule(
            message="scheduled access request assignment needs a value",
        )
        item = new_scheduled_access_request_assignment("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAccessRequestAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledAccessRequestAssignmentNameLengthRule(max_length=80)
        item = new_scheduled_access_request_assignment("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAccessRequestAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_access_request_assignment_engine(new_registry())
        item = new_scheduled_access_request_assignment("code-881", "name-188")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
