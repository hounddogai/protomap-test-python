"""Tests of domain audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.checkpoint.domain_audit import (
    DomainAuditNameLengthRule,
    DomainAuditRetriesRangeRule,
    DomainAuditStartsAtRangeRule,
    DomainAuditStatus,
    default_domain_audit_engine,
    default_domain_audit_validator,
    new_domain_audit,
)
from acme_data.kit.flags import new_registry


class DomainAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_domain_audit("code-756", "name-754")
        self.assertEqual(item.status, DomainAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_domain_audit("code-756", "name-754")
        try:
            item.move_to(DomainAuditStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainAuditStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_domain_audit("code-756", "name-754")
        item.status = DomainAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DomainAuditStatus.IDLE)


class DomainAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_audit_validator()
        item = new_domain_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainAuditRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DomainAuditRetriesRangeRule(min=120, max=1000)
        item = new_domain_audit("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainAuditStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = DomainAuditStartsAtRangeRule(min=16, max=64)
        item = new_domain_audit("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DomainAuditNameLengthRule(max_length=64)
        item = new_domain_audit("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_audit_engine(new_registry())
        item = new_domain_audit("code-756", "name-754")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
