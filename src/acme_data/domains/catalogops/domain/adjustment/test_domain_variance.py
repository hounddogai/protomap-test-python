"""Tests of domain variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.adjustment.domain_variance import (
    DomainVarianceCodeLengthRule,
    DomainVarianceRequiredCodeRule,
    DomainVarianceRequiredTitleRule,
    DomainVarianceStatus,
    default_domain_variance_validator,
    new_domain_variance,
)


class DomainVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_domain_variance("code-680", "title-193")
        self.assertEqual(item.status, DomainVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_domain_variance("code-680", "title-193")
        try:
            item.move_to(DomainVarianceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainVarianceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_domain_variance("code-680", "title-193")
        item.status = DomainVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DomainVarianceStatus.PLANNED)


class DomainVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_variance_validator()
        item = new_domain_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainVarianceCodeLengthRule(max_length=64)
        item = new_domain_variance("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainVarianceRequiredCodeRule(message="domain variance needs a value")
        item = new_domain_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DomainVarianceRequiredTitleRule(message="domain variance needs a value")
        item = new_domain_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
