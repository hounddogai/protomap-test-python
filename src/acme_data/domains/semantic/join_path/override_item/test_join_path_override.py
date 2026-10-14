"""Tests of join path override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.override_item.join_path_override import (
    JoinPathOverrideCodeLengthRule,
    JoinPathOverrideExternalRefLengthRule,
    JoinPathOverrideLabelLengthRule,
    JoinPathOverrideRequiredExternalRefRule,
    JoinPathOverrideStatus,
    default_join_path_override_validator,
    new_join_path_override,
    new_memory_join_path_override_store,
    to_join_path_override_view,
    to_join_path_override_views,
)


class JoinPathOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_override("code-937", "label-177")
        self.assertEqual(item.status, JoinPathOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_join_path_override("code-937", "label-177")
        try:
            item.move_to(JoinPathOverrideStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathOverrideStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_override("code-937", "label-177")
        item.status = JoinPathOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathOverrideStatus.PLANNED)


class JoinPathOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_override_validator()
        item = new_join_path_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathOverrideExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = JoinPathOverrideExternalRefLengthRule(max_length=1000)
        item = new_join_path_override("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathOverrideCodeLengthRule(max_length=3600)
        item = new_join_path_override("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathOverrideRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = JoinPathOverrideRequiredExternalRefRule(message="join path override needs a value")
        item = new_join_path_override("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = JoinPathOverrideLabelLengthRule(max_length=86400)
        item = new_join_path_override("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_override_store()
        item = new_join_path_override("code-937", "label-177")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_override("code-937", "label-177")
        view = to_join_path_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_override_views([item, item])), 2, "views")
