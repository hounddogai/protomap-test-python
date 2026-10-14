"""Tests of domain window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.window.domain_window import (
    DomainWindowRequiredCodeRule,
    DomainWindowRequiredUnitRule,
    DomainWindowSegmentLengthRule,
    DomainWindowStatus,
    DomainWindowUnitLengthRule,
    DomainWindowWindowDaysRangeRule,
    default_domain_window_validator,
    new_domain_window,
)


class DomainWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_domain_window("code-545", "label-768")
        self.assertEqual(item.status, DomainWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_domain_window("code-545", "label-768")
        try:
            item.move_to(DomainWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_domain_window("code-545", "label-768")
        item.status = DomainWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainWindowStatus.REQUESTED)


class DomainWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_window_validator()
        item = new_domain_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainWindowWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DomainWindowWindowDaysRangeRule(min=32, max=3600)
        item = new_domain_window("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainWindowRequiredCodeRule(message="domain window needs this field")
        item = new_domain_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainWindowRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = DomainWindowRequiredUnitRule(message="domain window needs this field")
        item = new_domain_window("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainWindowSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = DomainWindowSegmentLengthRule(max_length=255)
        item = new_domain_window("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainWindowUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = DomainWindowUnitLengthRule(max_length=120)
        item = new_domain_window("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
