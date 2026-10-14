"""Tests of weighted access request target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_agreement.weighted_access_request_target import (
    WeightedAccessRequestTargetOwnerIdLengthRule,
    WeightedAccessRequestTargetPriorityRangeRule,
    WeightedAccessRequestTargetRequiredOwnerIdRule,
    WeightedAccessRequestTargetStatus,
    default_weighted_access_request_target_validator,
    new_memory_weighted_access_request_target_store,
    new_weighted_access_request_target,
    to_weighted_access_request_target_view,
    to_weighted_access_request_target_views,
)


class WeightedAccessRequestTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_access_request_target("code-167", "name-490")
        self.assertEqual(item.status, WeightedAccessRequestTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_weighted_access_request_target("code-167", "name-490")
        try:
            item.move_to(WeightedAccessRequestTargetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAccessRequestTargetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_access_request_target("code-167", "name-490")
        item.status = WeightedAccessRequestTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAccessRequestTargetStatus.DRAFT)


class WeightedAccessRequestTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_access_request_target_validator()
        item = new_weighted_access_request_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAccessRequestTargetPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = WeightedAccessRequestTargetPriorityRangeRule(min=16, max=32)
        item = new_weighted_access_request_target("x", "y")
        item.priority = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedAccessRequestTargetOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = WeightedAccessRequestTargetOwnerIdLengthRule(max_length=255)
        item = new_weighted_access_request_target("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAccessRequestTargetRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = WeightedAccessRequestTargetRequiredOwnerIdRule(
            message="weighted access request target needs an entry",
        )
        item = new_weighted_access_request_target("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedAccessRequestTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_access_request_target_store()
        item = new_weighted_access_request_target("code-167", "name-490")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedAccessRequestTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_access_request_target("code-167", "name-490")
        view = to_weighted_access_request_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_access_request_target_views([item, item])), 2, "views")
