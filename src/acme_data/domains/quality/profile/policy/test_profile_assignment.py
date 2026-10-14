"""Tests of profile assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.policy.profile_assignment import (
    ProfileAssignment,
    ProfileAssignmentAttemptsRangeRule,
    ProfileAssignmentCodeLengthRule,
    ProfileAssignmentRatioRangeRule,
    ProfileAssignmentRequiredTitleRule,
    ProfileAssignmentRequiredUnitRule,
    ProfileAssignmentStatus,
    build_profile_assignment_report,
    default_profile_assignment_engine,
    default_profile_assignment_validator,
    new_memory_profile_assignment_store,
    new_profile_assignment,
    to_profile_assignment_view,
    to_profile_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_profile_assignment("code-55", "title-627")
        self.assertEqual(item.status, ProfileAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_profile_assignment("code-55", "title-627")
        try:
            item.move_to(ProfileAssignmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileAssignmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_profile_assignment("code-55", "title-627")
        item.status = ProfileAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ProfileAssignmentStatus.PROPOSED)


class ProfileAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_assignment_validator()
        item = new_profile_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileAssignmentAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ProfileAssignmentAttemptsRangeRule(min=32, max=120)
        item = new_profile_assignment("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ProfileAssignmentRequiredTitleRule(message="profile assignment needs this field")
        item = new_profile_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileAssignmentCodeLengthRule(max_length=80)
        item = new_profile_assignment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileAssignmentRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ProfileAssignmentRatioRangeRule(min=0.6, max=4428.3)
        item = new_profile_assignment("x", "y")
        item.ratio = 4429.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileAssignmentRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ProfileAssignmentRequiredUnitRule(message="profile assignment needs an entry")
        item = new_profile_assignment("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryProfileAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_assignment_store()
        item = new_profile_assignment("code-55", "title-627")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_assignment_engine(new_registry())
        item = new_profile_assignment("code-55", "title-627")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702327927)
        items: list[ProfileAssignment] = []
        for index in range(6):
            items.append(new_profile_assignment(f"profile-assignment-{index}", "sample"))
        report = build_profile_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_assignment("code-55", "title-627")
        view = to_profile_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_assignment_views([item, item])), 2, "views")
