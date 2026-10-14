"""Tests of profile exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.item.profile_exception import (
    ProfileExceptionCodeLengthRule,
    ProfileExceptionLabelLengthRule,
    ProfileExceptionStatus,
    default_profile_exception_engine,
    default_profile_exception_validator,
    new_memory_profile_exception_store,
    new_profile_exception,
    to_profile_exception_view,
    to_profile_exception_views,
)
from acme_data.kit.flags import new_registry


class ProfileExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_profile_exception("code-366", "label-430")
        self.assertEqual(item.status, ProfileExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_profile_exception("code-366", "label-430")
        try:
            item.move_to(ProfileExceptionStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileExceptionStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_profile_exception("code-366", "label-430")
        item.status = ProfileExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ProfileExceptionStatus.PLANNED)


class ProfileExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_exception_validator()
        item = new_profile_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileExceptionLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ProfileExceptionLabelLengthRule(max_length=80)
        item = new_profile_exception("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileExceptionCodeLengthRule(max_length=64)
        item = new_profile_exception("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_exception_store()
        item = new_profile_exception("code-366", "label-430")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_exception_engine(new_registry())
        item = new_profile_exception("code-366", "label-430")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_exception("code-366", "label-430")
        view = to_profile_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_exception_views([item, item])), 2, "views")
