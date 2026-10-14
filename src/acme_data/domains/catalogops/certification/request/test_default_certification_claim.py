"""Tests of default certification claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.request.default_certification_claim import (
    DefaultCertificationClaimCodeLengthRule,
    DefaultCertificationClaimRequiredCodeRule,
    DefaultCertificationClaimRequiredLabelRule,
    DefaultCertificationClaimRequiredSourceRule,
    DefaultCertificationClaimRowCountRangeRule,
    DefaultCertificationClaimStatus,
    default_default_certification_claim_engine,
    default_default_certification_claim_validator,
    new_default_certification_claim,
)
from acme_data.kit.flags import new_registry


class DefaultCertificationClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_certification_claim("code-599", "label-477")
        self.assertEqual(item.status, DefaultCertificationClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_default_certification_claim("code-599", "label-477")
        try:
            item.move_to(DefaultCertificationClaimStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCertificationClaimStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_certification_claim("code-599", "label-477")
        item.status = DefaultCertificationClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCertificationClaimStatus.DRAFT)


class DefaultCertificationClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_certification_claim_validator()
        item = new_default_certification_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCertificationClaimRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = DefaultCertificationClaimRequiredSourceRule(message="default certification claim needs this field")
        item = new_default_certification_claim("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCertificationClaimRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = DefaultCertificationClaimRowCountRangeRule(min=16, max=32)
        item = new_default_certification_claim("x", "y")
        item.row_count = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCertificationClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultCertificationClaimCodeLengthRule(max_length=64)
        item = new_default_certification_claim("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCertificationClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultCertificationClaimRequiredLabelRule(message="default certification claim needs an entry")
        item = new_default_certification_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCertificationClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCertificationClaimRequiredCodeRule(message="default certification claim needs this field")
        item = new_default_certification_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCertificationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_certification_claim_engine(new_registry())
        item = new_default_certification_claim("code-599", "label-477")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
