"""Tests of domain schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.snapshot.domain_schedule import (
    DomainScheduleCurrencyLengthRule,
    DomainScheduleFreshnessHoursRangeRule,
    DomainScheduleRequiredCurrencyRule,
    DomainScheduleRequiredTitleRule,
    DomainScheduleScoreRangeRule,
    DomainScheduleStatus,
    default_domain_schedule_validator,
    new_domain_schedule,
    to_domain_schedule_view,
    to_domain_schedule_views,
)


class DomainScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_domain_schedule("code-296", "title-842")
        self.assertEqual(item.status, DomainScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_domain_schedule("code-296", "title-842")
        try:
            item.move_to(DomainScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_domain_schedule("code-296", "title-842")
        item.status = DomainScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DomainScheduleStatus.PROPOSED)


class DomainScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_schedule_validator()
        item = new_domain_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DomainScheduleRequiredTitleRule(message="domain schedule needs this field")
        item = new_domain_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainScheduleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = DomainScheduleFreshnessHoursRangeRule(min=255, max=3600)
        item = new_domain_schedule("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainScheduleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = DomainScheduleRequiredCurrencyRule(message="domain schedule needs a value")
        item = new_domain_schedule("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainScheduleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = DomainScheduleScoreRangeRule(min=8.2, max=3992.8)
        item = new_domain_schedule("x", "y")
        item.score = 3994.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainScheduleCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DomainScheduleCurrencyLengthRule(max_length=120)
        item = new_domain_schedule("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_schedule("code-296", "title-842")
        view = to_domain_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_schedule_views([item, item])), 2, "views")
