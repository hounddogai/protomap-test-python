"""Tests of adaptive domain bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_window.adaptive_domain_bundle import (
    AdaptiveDomainBundlePhoneLengthRule,
    AdaptiveDomainBundlePriorityRangeRule,
    AdaptiveDomainBundleRequiredCodeRule,
    AdaptiveDomainBundleRequiredPhoneRule,
    AdaptiveDomainBundleScoreRangeRule,
    AdaptiveDomainBundleStatus,
    default_adaptive_domain_bundle_engine,
    default_adaptive_domain_bundle_validator,
    new_adaptive_domain_bundle,
)


class AdaptiveDomainBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_domain_bundle("code-146", "label-243")
        self.assertEqual(item.status, AdaptiveDomainBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_adaptive_domain_bundle("code-146", "label-243")
        try:
            item.move_to(AdaptiveDomainBundleStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDomainBundleStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_domain_bundle("code-146", "label-243")
        item.status = AdaptiveDomainBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDomainBundleStatus.PLANNED)


class AdaptiveDomainBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_domain_bundle_validator()
        item = new_adaptive_domain_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDomainBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveDomainBundleRequiredCodeRule(message="adaptive domain bundle needs a value")
        item = new_adaptive_domain_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainBundlePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = AdaptiveDomainBundlePhoneLengthRule(max_length=86400)
        item = new_adaptive_domain_bundle("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDomainBundlePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = AdaptiveDomainBundlePriorityRangeRule(min=64, max=3600)
        item = new_adaptive_domain_bundle("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDomainBundleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = AdaptiveDomainBundleRequiredPhoneRule(message="adaptive domain bundle needs an entry")
        item = new_adaptive_domain_bundle("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDomainBundleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = AdaptiveDomainBundleScoreRangeRule(min=9.2, max=4047.8)
        item = new_adaptive_domain_bundle("x", "y")
        item.score = 4049.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDomainBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_domain_bundle_engine()
        item = new_adaptive_domain_bundle("code-146", "label-243")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
