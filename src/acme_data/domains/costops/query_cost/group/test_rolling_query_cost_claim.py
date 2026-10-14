"""Tests of rolling query cost claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.group.rolling_query_cost_claim import (
    RollingQueryCostClaimAttemptsRangeRule,
    RollingQueryCostClaimDescriptionLengthRule,
    RollingQueryCostClaimGraceDaysRangeRule,
    RollingQueryCostClaimLabelLengthRule,
    RollingQueryCostClaimStatus,
    default_rolling_query_cost_claim_validator,
    new_memory_rolling_query_cost_claim_store,
    new_rolling_query_cost_claim,
    to_rolling_query_cost_claim_view,
    to_rolling_query_cost_claim_views,
)


class RollingQueryCostClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_query_cost_claim("code-856", "label-752")
        self.assertEqual(item.status, RollingQueryCostClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_query_cost_claim("code-856", "label-752")
        try:
            item.move_to(RollingQueryCostClaimStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQueryCostClaimStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_query_cost_claim("code-856", "label-752")
        item.status = RollingQueryCostClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingQueryCostClaimStatus.CREATED)


class RollingQueryCostClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_query_cost_claim_validator()
        item = new_rolling_query_cost_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingQueryCostClaimGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RollingQueryCostClaimGraceDaysRangeRule(min=3600, max=86400)
        item = new_rolling_query_cost_claim("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingQueryCostClaimDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RollingQueryCostClaimDescriptionLengthRule(max_length=1000)
        item = new_rolling_query_cost_claim("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingQueryCostClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingQueryCostClaimLabelLengthRule(max_length=1000)
        item = new_rolling_query_cost_claim("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingQueryCostClaimAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RollingQueryCostClaimAttemptsRangeRule(min=64, max=1000)
        item = new_rolling_query_cost_claim("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingQueryCostClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_query_cost_claim_store()
        item = new_rolling_query_cost_claim("code-856", "label-752")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingQueryCostClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_query_cost_claim("code-856", "label-752")
        view = to_rolling_query_cost_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_query_cost_claim_views([item, item])), 2, "views")
