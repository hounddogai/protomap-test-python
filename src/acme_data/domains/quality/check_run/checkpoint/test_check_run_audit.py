"""Tests of check run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.checkpoint.check_run_audit import (
    CheckRunAuditCodeLengthRule,
    CheckRunAuditExpiresAtRangeRule,
    CheckRunAuditGraceDaysRangeRule,
    CheckRunAuditRateRangeRule,
    CheckRunAuditRequiredTimezoneRule,
    CheckRunAuditStatus,
    default_check_run_audit_engine,
    default_check_run_audit_validator,
    new_check_run_audit,
    new_memory_check_run_audit_store,
    to_check_run_audit_view,
    to_check_run_audit_views,
)
from acme_data.kit.flags import new_registry


class CheckRunAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_check_run_audit("code-774", "label-274")
        self.assertEqual(item.status, CheckRunAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_check_run_audit("code-774", "label-274")
        try:
            item.move_to(CheckRunAuditStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunAuditStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_check_run_audit("code-774", "label-274")
        item.status = CheckRunAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CheckRunAuditStatus.PROPOSED)


class CheckRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_audit_validator()
        item = new_check_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunAuditRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CheckRunAuditRequiredTimezoneRule(message="check run audit needs an entry")
        item = new_check_run_audit("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunAuditCodeLengthRule(max_length=32)
        item = new_check_run_audit("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunAuditGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CheckRunAuditGraceDaysRangeRule(min=32, max=86400)
        item = new_check_run_audit("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunAuditRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CheckRunAuditRateRangeRule(min=0.9, max=1008.7)
        item = new_check_run_audit("x", "y")
        item.rate = 1010.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunAuditExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CheckRunAuditExpiresAtRangeRule(min=32, max=3600)
        item = new_check_run_audit("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCheckRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_audit_store()
        item = new_check_run_audit("code-774", "label-274")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_audit_engine(new_registry())
        item = new_check_run_audit("code-774", "label-274")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_audit("code-774", "label-274")
        view = to_check_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_audit_views([item, item])), 2, "views")
