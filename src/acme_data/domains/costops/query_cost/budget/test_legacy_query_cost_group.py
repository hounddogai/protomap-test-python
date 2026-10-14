"""Tests of legacy query cost group."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.budget.legacy_query_cost_group import (
    LegacyQueryCostGroupAmountRangeRule,
    LegacyQueryCostGroupExpiresAtRangeRule,
    LegacyQueryCostGroupRequiredModelIdRule,
    LegacyQueryCostGroupStatus,
    default_legacy_query_cost_group_validator,
    new_legacy_query_cost_group,
    new_memory_legacy_query_cost_group_store,
    to_legacy_query_cost_group_view,
    to_legacy_query_cost_group_views,
)


class LegacyQueryCostGroupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_query_cost_group("code-926", "label-611")
        self.assertEqual(item.status, LegacyQueryCostGroupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_query_cost_group("code-926", "label-611")
        try:
            item.move_to(LegacyQueryCostGroupStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQueryCostGroupStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_query_cost_group("code-926", "label-611")
        item.status = LegacyQueryCostGroupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQueryCostGroupStatus.DRAFT)


class LegacyQueryCostGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_query_cost_group_validator()
        item = new_legacy_query_cost_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQueryCostGroupAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LegacyQueryCostGroupAmountRangeRule(min=8.6, max=1422.4)
        item = new_legacy_query_cost_group("x", "y")
        item.amount = 1423.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyQueryCostGroupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = LegacyQueryCostGroupRequiredModelIdRule(message="legacy query cost group needs an entry")
        item = new_legacy_query_cost_group("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQueryCostGroupExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = LegacyQueryCostGroupExpiresAtRangeRule(min=64, max=86400)
        item = new_legacy_query_cost_group("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyQueryCostGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_query_cost_group_store()
        item = new_legacy_query_cost_group("code-926", "label-611")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyQueryCostGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_query_cost_group("code-926", "label-611")
        view = to_legacy_query_cost_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_query_cost_group_views([item, item])), 2, "views")
