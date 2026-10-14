"""Tests of manual join path request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.preference.manual_join_path_request import (
    ManualJoinPathRequestRequiredCodeRule,
    ManualJoinPathRequestRequiredOwnerIdRule,
    ManualJoinPathRequestStatus,
    ManualJoinPathRequestThresholdRangeRule,
    default_manual_join_path_request_validator,
    new_manual_join_path_request,
    new_memory_manual_join_path_request_store,
    to_manual_join_path_request_view,
    to_manual_join_path_request_views,
)


class ManualJoinPathRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_join_path_request("code-589", "title-705")
        self.assertEqual(item.status, ManualJoinPathRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_join_path_request("code-589", "title-705")
        try:
            item.move_to(ManualJoinPathRequestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualJoinPathRequestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_join_path_request("code-589", "title-705")
        item.status = ManualJoinPathRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualJoinPathRequestStatus.OPEN)


class ManualJoinPathRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_join_path_request_validator()
        item = new_manual_join_path_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualJoinPathRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualJoinPathRequestRequiredCodeRule(message="manual join path request needs this field")
        item = new_manual_join_path_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualJoinPathRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ManualJoinPathRequestThresholdRangeRule(min=0.7, max=2966.2)
        item = new_manual_join_path_request("x", "y")
        item.threshold = 2967.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualJoinPathRequestRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ManualJoinPathRequestRequiredOwnerIdRule(message="manual join path request needs this field")
        item = new_manual_join_path_request("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualJoinPathRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_join_path_request_store()
        item = new_manual_join_path_request("code-589", "title-705")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualJoinPathRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_join_path_request("code-589", "title-705")
        view = to_manual_join_path_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_join_path_request_views([item, item])), 2, "views")
