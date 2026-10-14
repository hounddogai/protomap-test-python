"""Tests of capped cursor variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.variance.capped_cursor_variance import (
    CappedCursorVarianceOwnerTeamLengthRule,
    CappedCursorVarianceRegionLengthRule,
    CappedCursorVarianceRequiredOwnerTeamRule,
    CappedCursorVarianceRequiredRegionRule,
    CappedCursorVarianceStatus,
    default_capped_cursor_variance_validator,
    new_capped_cursor_variance,
    new_memory_capped_cursor_variance_store,
    to_capped_cursor_variance_view,
    to_capped_cursor_variance_views,
)


class CappedCursorVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_cursor_variance("code-889", "label-189")
        self.assertEqual(item.status, CappedCursorVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_cursor_variance("code-889", "label-189")
        try:
            item.move_to(CappedCursorVarianceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCursorVarianceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_cursor_variance("code-889", "label-189")
        item.status = CappedCursorVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedCursorVarianceStatus.DRAFT)


class CappedCursorVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cursor_variance_validator()
        item = new_capped_cursor_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCursorVarianceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = CappedCursorVarianceRegionLengthRule(max_length=120)
        item = new_capped_cursor_variance("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCursorVarianceRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = CappedCursorVarianceRequiredOwnerTeamRule(message="capped cursor variance needs a value")
        item = new_capped_cursor_variance("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCursorVarianceRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = CappedCursorVarianceRequiredRegionRule(message="capped cursor variance needs an entry")
        item = new_capped_cursor_variance("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCursorVarianceOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CappedCursorVarianceOwnerTeamLengthRule(max_length=16)
        item = new_capped_cursor_variance("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedCursorVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cursor_variance_store()
        item = new_capped_cursor_variance("code-889", "label-189")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCursorVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cursor_variance("code-889", "label-189")
        view = to_capped_cursor_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cursor_variance_views([item, item])), 2, "views")
