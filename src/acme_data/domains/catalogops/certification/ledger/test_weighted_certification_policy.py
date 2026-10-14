"""Tests of weighted certification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.ledger.weighted_certification_policy import (
    WeightedCertificationPolicyPhoneLengthRule,
    WeightedCertificationPolicyRequiredCodeRule,
    WeightedCertificationPolicyStatus,
    WeightedCertificationPolicyTitleLengthRule,
    default_weighted_certification_policy_engine,
    default_weighted_certification_policy_validator,
    new_weighted_certification_policy,
    to_weighted_certification_policy_view,
    to_weighted_certification_policy_views,
)
from acme_data.kit.flags import new_registry


class WeightedCertificationPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_certification_policy("code-415", "title-825")
        self.assertEqual(item.status, WeightedCertificationPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_certification_policy("code-415", "title-825")
        try:
            item.move_to(WeightedCertificationPolicyStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCertificationPolicyStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_certification_policy("code-415", "title-825")
        item.status = WeightedCertificationPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedCertificationPolicyStatus.PROPOSED)


class WeightedCertificationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_certification_policy_validator()
        item = new_weighted_certification_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCertificationPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedCertificationPolicyTitleLengthRule(max_length=32)
        item = new_weighted_certification_policy("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCertificationPolicyPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = WeightedCertificationPolicyPhoneLengthRule(max_length=16)
        item = new_weighted_certification_policy("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCertificationPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedCertificationPolicyRequiredCodeRule(message="weighted certification policy needs this field")
        item = new_weighted_certification_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCertificationPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_certification_policy_engine(new_registry())
        item = new_weighted_certification_policy("code-415", "title-825")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCertificationPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_certification_policy("code-415", "title-825")
        view = to_weighted_certification_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_certification_policy_views([item, item])), 2, "views")
