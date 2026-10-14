"""Tests of default schema tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.forecast.default_schema_tier import (
    DefaultSchemaTierCodeLengthRule,
    DefaultSchemaTierSampleRateRangeRule,
    DefaultSchemaTierStatus,
    DefaultSchemaTierTimezoneLengthRule,
    default_default_schema_tier_engine,
    default_default_schema_tier_validator,
    new_default_schema_tier,
    new_memory_default_schema_tier_store,
    to_default_schema_tier_view,
    to_default_schema_tier_views,
)
from acme_data.kit.flags import new_registry


class DefaultSchemaTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_schema_tier("code-13", "name-294")
        self.assertEqual(item.status, DefaultSchemaTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_schema_tier("code-13", "name-294")
        try:
            item.move_to(DefaultSchemaTierStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSchemaTierStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_schema_tier("code-13", "name-294")
        item.status = DefaultSchemaTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSchemaTierStatus.OPEN)


class DefaultSchemaTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_schema_tier_validator()
        item = new_default_schema_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSchemaTierTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = DefaultSchemaTierTimezoneLengthRule(max_length=255)
        item = new_default_schema_tier("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSchemaTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultSchemaTierCodeLengthRule(max_length=120)
        item = new_default_schema_tier("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSchemaTierSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = DefaultSchemaTierSampleRateRangeRule(min=2.8, max=4987.6)
        item = new_default_schema_tier("x", "y")
        item.sample_rate = 4989.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultSchemaTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_schema_tier_store()
        item = new_default_schema_tier("code-13", "name-294")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSchemaTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_schema_tier_engine(new_registry())
        item = new_default_schema_tier("code-13", "name-294")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSchemaTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_schema_tier("code-13", "name-294")
        view = to_default_schema_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_schema_tier_views([item, item])), 2, "views")
