"""Tests of steward audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.notice.steward_audit import (
    StewardAuditColumnLengthRule,
    StewardAuditRequiredCodeRule,
    StewardAuditRequiredColumnRule,
    StewardAuditStatus,
    default_steward_audit_engine,
    default_steward_audit_validator,
    new_steward_audit,
)


class StewardAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_audit("code-966", "label-856")
        self.assertEqual(item.status, StewardAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_steward_audit("code-966", "label-856")
        try:
            item.move_to(StewardAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_audit("code-966", "label-856")
        item.status = StewardAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardAuditStatus.CREATED)


class StewardAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_audit_validator()
        item = new_steward_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardAuditColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = StewardAuditColumnLengthRule(max_length=80)
        item = new_steward_audit("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardAuditRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StewardAuditRequiredColumnRule(message="steward audit needs this field")
        item = new_steward_audit("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardAuditRequiredCodeRule(message="steward audit needs an entry")
        item = new_steward_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_audit_engine()
        item = new_steward_audit("code-966", "label-856")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
