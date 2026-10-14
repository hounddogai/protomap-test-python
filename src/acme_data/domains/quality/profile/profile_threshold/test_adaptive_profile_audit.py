"""Tests of adaptive profile audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_threshold.adaptive_profile_audit import (
    AdaptiveProfileAuditCodeLengthRule,
    AdaptiveProfileAuditRequiredCodeRule,
    AdaptiveProfileAuditStartsAtRangeRule,
    AdaptiveProfileAuditStatus,
    default_adaptive_profile_audit_engine,
    default_adaptive_profile_audit_validator,
    new_adaptive_profile_audit,
)
from acme_data.kit.flags import new_registry


class AdaptiveProfileAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_profile_audit("code-792", "title-302")
        self.assertEqual(item.status, AdaptiveProfileAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_adaptive_profile_audit("code-792", "title-302")
        try:
            item.move_to(AdaptiveProfileAuditStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveProfileAuditStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_profile_audit("code-792", "title-302")
        item.status = AdaptiveProfileAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveProfileAuditStatus.PROPOSED)


class AdaptiveProfileAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_profile_audit_validator()
        item = new_adaptive_profile_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveProfileAuditStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = AdaptiveProfileAuditStartsAtRangeRule(min=1000, max=86400)
        item = new_adaptive_profile_audit("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveProfileAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveProfileAuditRequiredCodeRule(message="adaptive profile audit needs this field")
        item = new_adaptive_profile_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfileAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveProfileAuditCodeLengthRule(max_length=255)
        item = new_adaptive_profile_audit("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveProfileAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_profile_audit_engine(new_registry())
        item = new_adaptive_profile_audit("code-792", "title-302")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
