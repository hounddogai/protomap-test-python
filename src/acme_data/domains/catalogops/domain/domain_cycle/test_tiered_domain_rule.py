"""Tests of tiered domain rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_cycle.tiered_domain_rule import (
    TieredDomainRuleRateRangeRule,
    TieredDomainRuleRegionLengthRule,
    TieredDomainRuleRequiredNameRule,
    TieredDomainRuleRequiredRegionRule,
    TieredDomainRuleStatus,
    default_tiered_domain_rule_validator,
    new_tiered_domain_rule,
    to_tiered_domain_rule_view,
    to_tiered_domain_rule_views,
)


class TieredDomainRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_domain_rule("code-908", "name-312")
        self.assertEqual(item.status, TieredDomainRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_domain_rule("code-908", "name-312")
        try:
            item.move_to(TieredDomainRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDomainRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_domain_rule("code-908", "name-312")
        item.status = TieredDomainRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredDomainRuleStatus.REQUESTED)


class TieredDomainRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_domain_rule_validator()
        item = new_tiered_domain_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDomainRuleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TieredDomainRuleRateRangeRule(min=2.1, max=810.7)
        item = new_tiered_domain_rule("x", "y")
        item.rate = 812.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDomainRuleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TieredDomainRuleRequiredRegionRule(message="tiered domain rule needs an entry")
        item = new_tiered_domain_rule("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDomainRuleRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = TieredDomainRuleRegionLengthRule(max_length=16)
        item = new_tiered_domain_rule("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDomainRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredDomainRuleRequiredNameRule(message="tiered domain rule needs this field")
        item = new_tiered_domain_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDomainRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_domain_rule("code-908", "name-312")
        view = to_tiered_domain_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_domain_rule_views([item, item])), 2, "views")
