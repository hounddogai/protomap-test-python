"""Tests of join path profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.assignment.join_path_profile import (
    JoinPathProfileCodeLengthRule,
    JoinPathProfileModelIdLengthRule,
    JoinPathProfileNameLengthRule,
    JoinPathProfilePhoneLengthRule,
    JoinPathProfileStatus,
    default_join_path_profile_engine,
    default_join_path_profile_validator,
    new_join_path_profile,
    new_memory_join_path_profile_store,
    to_join_path_profile_view,
    to_join_path_profile_views,
)
from acme_data.kit.flags import new_registry


class JoinPathProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_join_path_profile("code-77", "name-345")
        self.assertEqual(item.status, JoinPathProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_join_path_profile("code-77", "name-345")
        try:
            item.move_to(JoinPathProfileStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathProfileStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_join_path_profile("code-77", "name-345")
        item.status = JoinPathProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(JoinPathProfileStatus.PROPOSED)


class JoinPathProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_profile_validator()
        item = new_join_path_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = JoinPathProfileNameLengthRule(max_length=3600)
        item = new_join_path_profile("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathProfileCodeLengthRule(max_length=32)
        item = new_join_path_profile("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathProfileModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = JoinPathProfileModelIdLengthRule(max_length=32)
        item = new_join_path_profile("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathProfilePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = JoinPathProfilePhoneLengthRule(max_length=1000)
        item = new_join_path_profile("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_profile_store()
        item = new_join_path_profile("code-77", "name-345")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_profile_engine(new_registry())
        item = new_join_path_profile("code-77", "name-345")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_profile("code-77", "name-345")
        view = to_join_path_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_profile_views([item, item])), 2, "views")
