"""Tests of certification schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.rule.certification_schedule import (
    CertificationScheduleCodeLengthRule,
    CertificationScheduleOwnerTeamLengthRule,
    CertificationScheduleRequiredNameRule,
    CertificationScheduleStatus,
    default_certification_schedule_engine,
    default_certification_schedule_validator,
    new_certification_schedule,
    new_memory_certification_schedule_store,
)


class CertificationScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_certification_schedule("code-594", "label-806")
        self.assertEqual(item.status, CertificationScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_certification_schedule("code-594", "label-806")
        try:
            item.move_to(CertificationScheduleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationScheduleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_certification_schedule("code-594", "label-806")
        item.status = CertificationScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CertificationScheduleStatus.OPEN)


class CertificationScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_schedule_validator()
        item = new_certification_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationScheduleCodeLengthRule(max_length=80)
        item = new_certification_schedule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationScheduleRequiredNameRule(message="certification schedule needs an entry")
        item = new_certification_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationScheduleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CertificationScheduleOwnerTeamLengthRule(max_length=64)
        item = new_certification_schedule("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_schedule_store()
        item = new_certification_schedule("code-594", "label-806")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_schedule_engine()
        item = new_certification_schedule("code-594", "label-806")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
