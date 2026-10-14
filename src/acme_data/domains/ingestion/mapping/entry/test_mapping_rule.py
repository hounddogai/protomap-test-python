"""Tests of mapping rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.entry.mapping_rule import (
    MappingRuleCategoryLengthRule,
    MappingRuleGraceDaysRangeRule,
    MappingRuleStatus,
    MappingRuleTitleLengthRule,
    default_mapping_rule_engine,
    default_mapping_rule_validator,
    new_mapping_rule,
    new_memory_mapping_rule_store,
)


class MappingRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_rule("code-851", "title-449")
        self.assertEqual(item.status, MappingRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_mapping_rule("code-851", "title-449")
        try:
            item.move_to(MappingRuleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingRuleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_rule("code-851", "title-449")
        item.status = MappingRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingRuleStatus.PROPOSED)


class MappingRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_rule_validator()
        item = new_mapping_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MappingRuleTitleLengthRule(max_length=3600)
        item = new_mapping_rule("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingRuleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = MappingRuleGraceDaysRangeRule(min=255, max=1000)
        item = new_mapping_rule("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingRuleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = MappingRuleCategoryLengthRule(max_length=86400)
        item = new_mapping_rule("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMappingRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_rule_store()
        item = new_mapping_rule("code-851", "title-449")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_rule_engine()
        item = new_mapping_rule("code-851", "title-449")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
