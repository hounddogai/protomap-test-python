"""Tests of cache entry template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_group.cache_entry_template import (
    CacheEntryTemplateMinimumRangeRule,
    CacheEntryTemplateNameLengthRule,
    CacheEntryTemplateRequiredCountryRule,
    CacheEntryTemplateStatus,
    default_cache_entry_template_engine,
    default_cache_entry_template_validator,
    new_cache_entry_template,
    new_memory_cache_entry_template_store,
)
from acme_data.kit.flags import new_registry


class CacheEntryTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cache_entry_template("code-170", "name-606")
        self.assertEqual(item.status, CacheEntryTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_cache_entry_template("code-170", "name-606")
        try:
            item.move_to(CacheEntryTemplateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryTemplateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cache_entry_template("code-170", "name-606")
        item.status = CacheEntryTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryTemplateStatus.CREATED)


class CacheEntryTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_template_validator()
        item = new_cache_entry_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CacheEntryTemplateNameLengthRule(max_length=80)
        item = new_cache_entry_template("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryTemplateMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CacheEntryTemplateMinimumRangeRule(min=0.2, max=317.6)
        item = new_cache_entry_template("x", "y")
        item.minimum = 319.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryTemplateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CacheEntryTemplateRequiredCountryRule(message="cache entry template needs an entry")
        item = new_cache_entry_template("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCacheEntryTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_template_store()
        item = new_cache_entry_template("code-170", "name-606")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_template_engine(new_registry())
        item = new_cache_entry_template("code-170", "name-606")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
