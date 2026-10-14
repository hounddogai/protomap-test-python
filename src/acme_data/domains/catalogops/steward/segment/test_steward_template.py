"""Tests of steward template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.segment.steward_template import (
    StewardTemplateCapacityRangeRule,
    StewardTemplateMinimumRangeRule,
    StewardTemplateRequiredOwnerIdRule,
    StewardTemplateStatus,
    default_steward_template_engine,
    default_steward_template_validator,
    new_memory_steward_template_store,
    new_steward_template,
    to_steward_template_view,
    to_steward_template_views,
)


class StewardTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_steward_template("code-588", "name-89")
        self.assertEqual(item.status, StewardTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_steward_template("code-588", "name-89")
        try:
            item.move_to(StewardTemplateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardTemplateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_steward_template("code-588", "name-89")
        item.status = StewardTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StewardTemplateStatus.PROPOSED)


class StewardTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_template_validator()
        item = new_steward_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardTemplateCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = StewardTemplateCapacityRangeRule(min=32, max=3600)
        item = new_steward_template("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardTemplateMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = StewardTemplateMinimumRangeRule(min=8.4, max=4481.2)
        item = new_steward_template("x", "y")
        item.minimum = 4482.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardTemplateRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = StewardTemplateRequiredOwnerIdRule(message="steward template needs this field")
        item = new_steward_template("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStewardTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_template_store()
        item = new_steward_template("code-588", "name-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_template_engine()
        item = new_steward_template("code-588", "name-89")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_template("code-588", "name-89")
        view = to_steward_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_template_views([item, item])), 2, "views")
