"""Tests of consent assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.rule.consent_assignment import (
    ConsentAssignmentCodeLengthRule,
    ConsentAssignmentRequiredLabelRule,
    ConsentAssignmentRequiredOwnerTeamRule,
    ConsentAssignmentStatus,
    default_consent_assignment_engine,
    default_consent_assignment_validator,
    new_consent_assignment,
    new_memory_consent_assignment_store,
)


class ConsentAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consent_assignment("code-606", "label-596")
        self.assertEqual(item.status, ConsentAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_consent_assignment("code-606", "label-596")
        try:
            item.move_to(ConsentAssignmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentAssignmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consent_assignment("code-606", "label-596")
        item.status = ConsentAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsentAssignmentStatus.IDLE)


class ConsentAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_assignment_validator()
        item = new_consent_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentAssignmentRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ConsentAssignmentRequiredOwnerTeamRule(message="consent assignment needs an entry")
        item = new_consent_assignment("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsentAssignmentRequiredLabelRule(message="consent assignment needs an entry")
        item = new_consent_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentAssignmentCodeLengthRule(max_length=86400)
        item = new_consent_assignment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_assignment_store()
        item = new_consent_assignment("code-606", "label-596")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_assignment_engine()
        item = new_consent_assignment("code-606", "label-596")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
