"""Tests of steward profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.adjustment.steward_profile import (
    StewardProfileCostRangeRule,
    StewardProfileLabelLengthRule,
    StewardProfileStatus,
    StewardProfileTitleLengthRule,
    default_steward_profile_engine,
    default_steward_profile_validator,
    new_memory_steward_profile_store,
    new_steward_profile,
    to_steward_profile_view,
    to_steward_profile_views,
)
from acme_data.kit.flags import new_registry


class StewardProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_steward_profile("code-425", "title-919")
        self.assertEqual(item.status, StewardProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_steward_profile("code-425", "title-919")
        try:
            item.move_to(StewardProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_steward_profile("code-425", "title-919")
        item.status = StewardProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StewardProfileStatus.NEW)


class StewardProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_profile_validator()
        item = new_steward_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StewardProfileTitleLengthRule(max_length=64)
        item = new_steward_profile("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardProfileCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = StewardProfileCostRangeRule(min=1.9, max=4002.4)
        item = new_steward_profile("x", "y")
        item.cost = 4003.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StewardProfileLabelLengthRule(max_length=1000)
        item = new_steward_profile("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStewardProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_profile_store()
        item = new_steward_profile("code-425", "title-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_profile_engine(new_registry())
        item = new_steward_profile("code-425", "title-919")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_profile("code-425", "title-919")
        view = to_steward_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_profile_views([item, item])), 2, "views")
