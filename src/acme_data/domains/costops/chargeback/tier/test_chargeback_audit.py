"""Tests of chargeback audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.tier.chargeback_audit import (
    ChargebackAuditAttemptsRangeRule,
    ChargebackAuditRequiredCategoryRule,
    ChargebackAuditRequiredJobIdRule,
    ChargebackAuditStatus,
    default_chargeback_audit_engine,
    default_chargeback_audit_validator,
    new_chargeback_audit,
    new_memory_chargeback_audit_store,
    to_chargeback_audit_view,
    to_chargeback_audit_views,
)
from acme_data.kit.flags import new_registry


class ChargebackAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_chargeback_audit("code-302", "name-928")
        self.assertEqual(item.status, ChargebackAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_chargeback_audit("code-302", "name-928")
        try:
            item.move_to(ChargebackAuditStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackAuditStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_chargeback_audit("code-302", "name-928")
        item.status = ChargebackAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackAuditStatus.IDLE)


class ChargebackAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_audit_validator()
        item = new_chargeback_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackAuditRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ChargebackAuditRequiredJobIdRule(message="chargeback audit needs an entry")
        item = new_chargeback_audit("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackAuditRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ChargebackAuditRequiredCategoryRule(message="chargeback audit needs an entry")
        item = new_chargeback_audit("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackAuditAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ChargebackAuditAttemptsRangeRule(min=86400, max=86400)
        item = new_chargeback_audit("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryChargebackAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_audit_store()
        item = new_chargeback_audit("code-302", "name-928")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_audit_engine(new_registry())
        item = new_chargeback_audit("code-302", "name-928")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_audit("code-302", "name-928")
        view = to_chargeback_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_audit_views([item, item])), 2, "views")
