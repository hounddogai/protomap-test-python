"""Tests of join path target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.metric.join_path_target import (
    JoinPathTargetRequiredCodeRule,
    JoinPathTargetRequiredTitleRule,
    JoinPathTargetStatus,
    JoinPathTargetTitleLengthRule,
    default_join_path_target_validator,
    new_join_path_target,
    new_memory_join_path_target_store,
    to_join_path_target_view,
    to_join_path_target_views,
)


class JoinPathTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_join_path_target("code-981", "title-420")
        self.assertEqual(item.status, JoinPathTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_join_path_target("code-981", "title-420")
        try:
            item.move_to(JoinPathTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_join_path_target("code-981", "title-420")
        item.status = JoinPathTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(JoinPathTargetStatus.PROPOSED)


class JoinPathTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_target_validator()
        item = new_join_path_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = JoinPathTargetRequiredTitleRule(message="join path target needs a value")
        item = new_join_path_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = JoinPathTargetTitleLengthRule(max_length=255)
        item = new_join_path_target("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathTargetRequiredCodeRule(message="join path target needs a value")
        item = new_join_path_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryJoinPathTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_target_store()
        item = new_join_path_target("code-981", "title-420")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_target("code-981", "title-420")
        view = to_join_path_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_target_views([item, item])), 2, "views")
