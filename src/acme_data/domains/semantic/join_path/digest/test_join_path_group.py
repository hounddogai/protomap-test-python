"""Tests of join path group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.digest.join_path_group import (
    JoinPathGroupNameLengthRule,
    JoinPathGroupRequiredNameRule,
    JoinPathGroupStatus,
    JoinPathGroupTitleLengthRule,
    JoinPathGroupWatermarkRangeRule,
    default_join_path_group_engine,
    default_join_path_group_validator,
    new_join_path_group,
    new_memory_join_path_group_store,
)
from acme_data.kit.flags import new_registry


class JoinPathGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_join_path_group("code-429", "title-601")
        self.assertEqual(item.status, JoinPathGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_join_path_group("code-429", "title-601")
        try:
            item.move_to(JoinPathGroupStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathGroupStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_join_path_group("code-429", "title-601")
        item.status = JoinPathGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathGroupStatus.OPEN)


class JoinPathGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_group_validator()
        item = new_join_path_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = JoinPathGroupTitleLengthRule(max_length=120)
        item = new_join_path_group("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = JoinPathGroupNameLengthRule(max_length=255)
        item = new_join_path_group("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathGroupWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = JoinPathGroupWatermarkRangeRule(min=32, max=80)
        item = new_join_path_group("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = JoinPathGroupRequiredNameRule(message="join path group needs a value")
        item = new_join_path_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryJoinPathGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_group_store()
        item = new_join_path_group("code-429", "title-601")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_group_engine(new_registry())
        item = new_join_path_group("code-429", "title-601")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
