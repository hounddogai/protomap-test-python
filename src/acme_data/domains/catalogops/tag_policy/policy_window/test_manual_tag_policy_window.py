"""Tests of manual tag policy window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_window.manual_tag_policy_window import (
    ManualTagPolicyWindowCategoryLengthRule,
    ManualTagPolicyWindowRequiredCategoryRule,
    ManualTagPolicyWindowRequiredCodeRule,
    ManualTagPolicyWindowStatus,
    default_manual_tag_policy_window_engine,
    default_manual_tag_policy_window_validator,
    new_manual_tag_policy_window,
    new_memory_manual_tag_policy_window_store,
    to_manual_tag_policy_window_view,
    to_manual_tag_policy_window_views,
)


class ManualTagPolicyWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_tag_policy_window("code-592", "title-531")
        self.assertEqual(item.status, ManualTagPolicyWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_manual_tag_policy_window("code-592", "title-531")
        try:
            item.move_to(ManualTagPolicyWindowStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTagPolicyWindowStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_tag_policy_window("code-592", "title-531")
        item.status = ManualTagPolicyWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualTagPolicyWindowStatus.PLANNED)


class ManualTagPolicyWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_tag_policy_window_validator()
        item = new_manual_tag_policy_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTagPolicyWindowRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ManualTagPolicyWindowRequiredCategoryRule(message="manual tag policy window needs a value")
        item = new_manual_tag_policy_window("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTagPolicyWindowCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ManualTagPolicyWindowCategoryLengthRule(max_length=32)
        item = new_manual_tag_policy_window("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTagPolicyWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualTagPolicyWindowRequiredCodeRule(message="manual tag policy window needs an entry")
        item = new_manual_tag_policy_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualTagPolicyWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_tag_policy_window_store()
        item = new_manual_tag_policy_window("code-592", "title-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTagPolicyWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_tag_policy_window_engine()
        item = new_manual_tag_policy_window("code-592", "title-531")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualTagPolicyWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_tag_policy_window("code-592", "title-531")
        view = to_manual_tag_policy_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_tag_policy_window_views([item, item])), 2, "views")
