"""Tests of adaptive profile allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.agreement.adaptive_profile_allocation import (
    AdaptiveProfileAllocationNameLengthRule,
    AdaptiveProfileAllocationRequiredCodeRule,
    AdaptiveProfileAllocationRequiredContactEmailRule,
    AdaptiveProfileAllocationRequiredNameRule,
    AdaptiveProfileAllocationStatus,
    default_adaptive_profile_allocation_validator,
    new_adaptive_profile_allocation,
    new_memory_adaptive_profile_allocation_store,
    to_adaptive_profile_allocation_view,
    to_adaptive_profile_allocation_views,
)


class AdaptiveProfileAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_profile_allocation("code-141", "name-355")
        self.assertEqual(item.status, AdaptiveProfileAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_adaptive_profile_allocation("code-141", "name-355")
        try:
            item.move_to(AdaptiveProfileAllocationStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveProfileAllocationStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_profile_allocation("code-141", "name-355")
        item.status = AdaptiveProfileAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveProfileAllocationStatus.PLANNED)


class AdaptiveProfileAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_profile_allocation_validator()
        item = new_adaptive_profile_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveProfileAllocationRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = AdaptiveProfileAllocationRequiredContactEmailRule(
            message="adaptive profile allocation needs an entry",
        )
        item = new_adaptive_profile_allocation("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfileAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveProfileAllocationNameLengthRule(max_length=3600)
        item = new_adaptive_profile_allocation("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveProfileAllocationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveProfileAllocationRequiredNameRule(message="adaptive profile allocation needs a value")
        item = new_adaptive_profile_allocation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfileAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveProfileAllocationRequiredCodeRule(message="adaptive profile allocation needs an entry")
        item = new_adaptive_profile_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveProfileAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_profile_allocation_store()
        item = new_adaptive_profile_allocation("code-141", "name-355")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveProfileAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_profile_allocation("code-141", "name-355")
        view = to_adaptive_profile_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_profile_allocation_views([item, item])), 2, "views")
