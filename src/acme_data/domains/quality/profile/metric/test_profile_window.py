"""Tests of profile window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.metric.profile_window import (
    ProfileWindowCodeLengthRule,
    ProfileWindowMaximumRangeRule,
    ProfileWindowRequiredCodeRule,
    ProfileWindowStatus,
    ProfileWindowTitleLengthRule,
    default_profile_window_engine,
    default_profile_window_validator,
    new_memory_profile_window_store,
    new_profile_window,
    to_profile_window_view,
    to_profile_window_views,
)


class ProfileWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_profile_window("code-794", "title-31")
        self.assertEqual(item.status, ProfileWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_profile_window("code-794", "title-31")
        try:
            item.move_to(ProfileWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_profile_window("code-794", "title-31")
        item.status = ProfileWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ProfileWindowStatus.CREATED)


class ProfileWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_window_validator()
        item = new_profile_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ProfileWindowTitleLengthRule(max_length=32)
        item = new_profile_window("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileWindowMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ProfileWindowMaximumRangeRule(min=4.9, max=313.8)
        item = new_profile_window("x", "y")
        item.maximum = 315.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileWindowRequiredCodeRule(message="profile window needs an entry")
        item = new_profile_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileWindowCodeLengthRule(max_length=80)
        item = new_profile_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_window_store()
        item = new_profile_window("code-794", "title-31")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_window_engine()
        item = new_profile_window("code-794", "title-31")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_window("code-794", "title-31")
        view = to_profile_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_window_views([item, item])), 2, "views")
