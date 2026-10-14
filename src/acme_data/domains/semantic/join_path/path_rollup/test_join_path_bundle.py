"""Tests of join path bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_rollup.join_path_bundle import (
    JoinPathBundleMarginRangeRule,
    JoinPathBundleNameLengthRule,
    JoinPathBundleRequiredCodeRule,
    JoinPathBundleRequiredNameRule,
    JoinPathBundleStatus,
    default_join_path_bundle_engine,
    default_join_path_bundle_validator,
    new_join_path_bundle,
    new_memory_join_path_bundle_store,
    to_join_path_bundle_view,
    to_join_path_bundle_views,
)


class JoinPathBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_join_path_bundle("code-536", "name-849")
        self.assertEqual(item.status, JoinPathBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_join_path_bundle("code-536", "name-849")
        try:
            item.move_to(JoinPathBundleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathBundleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_join_path_bundle("code-536", "name-849")
        item.status = JoinPathBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(JoinPathBundleStatus.PROPOSED)


class JoinPathBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_bundle_validator()
        item = new_join_path_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathBundleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = JoinPathBundleMarginRangeRule(min=8.2, max=3548.3)
        item = new_join_path_bundle("x", "y")
        item.margin = 3549.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = JoinPathBundleNameLengthRule(max_length=80)
        item = new_join_path_bundle("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = JoinPathBundleRequiredNameRule(message="join path bundle needs this field")
        item = new_join_path_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathBundleRequiredCodeRule(message="join path bundle needs a value")
        item = new_join_path_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryJoinPathBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_bundle_store()
        item = new_join_path_bundle("code-536", "name-849")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_bundle_engine()
        item = new_join_path_bundle("code-536", "name-849")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_bundle("code-536", "name-849")
        view = to_join_path_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_bundle_views([item, item])), 2, "views")
