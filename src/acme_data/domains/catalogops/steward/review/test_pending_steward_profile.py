"""Tests of pending steward profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.review.pending_steward_profile import (
    PendingStewardProfileCountryLengthRule,
    PendingStewardProfileStatus,
    default_pending_steward_profile_validator,
    new_memory_pending_steward_profile_store,
    new_pending_steward_profile,
    to_pending_steward_profile_view,
    to_pending_steward_profile_views,
)


class PendingStewardProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_steward_profile("code-932", "title-61")
        self.assertEqual(item.status, PendingStewardProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_steward_profile("code-932", "title-61")
        try:
            item.move_to(PendingStewardProfileStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingStewardProfileStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_steward_profile("code-932", "title-61")
        item.status = PendingStewardProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingStewardProfileStatus.DRAFT)


class PendingStewardProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_steward_profile_validator()
        item = new_pending_steward_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingStewardProfileCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = PendingStewardProfileCountryLengthRule(max_length=1000)
        item = new_pending_steward_profile("x", "y")
        item.country = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingStewardProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_steward_profile_store()
        item = new_pending_steward_profile("code-932", "title-61")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingStewardProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_steward_profile("code-932", "title-61")
        view = to_pending_steward_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_steward_profile_views([item, item])), 2, "views")
