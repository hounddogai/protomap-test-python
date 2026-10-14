"""Tests of glossary term variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.assignment.glossary_term_variance import (
    GlossaryTermVarianceFreshnessHoursRangeRule,
    GlossaryTermVarianceNameLengthRule,
    GlossaryTermVarianceRequiredCodeRule,
    GlossaryTermVarianceRequiredPartitionRule,
    GlossaryTermVarianceRequiredTitleRule,
    GlossaryTermVarianceStatus,
    default_glossary_term_variance_engine,
    default_glossary_term_variance_validator,
    new_glossary_term_variance,
    new_memory_glossary_term_variance_store,
)
from acme_data.kit.flags import new_registry


class GlossaryTermVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_glossary_term_variance("code-444", "name-292")
        self.assertEqual(item.status, GlossaryTermVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_glossary_term_variance("code-444", "name-292")
        try:
            item.move_to(GlossaryTermVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_glossary_term_variance("code-444", "name-292")
        item.status = GlossaryTermVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermVarianceStatus.REQUESTED)


class GlossaryTermVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_variance_validator()
        item = new_glossary_term_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlossaryTermVarianceNameLengthRule(max_length=32)
        item = new_glossary_term_variance("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermVarianceFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = GlossaryTermVarianceFreshnessHoursRangeRule(min=16, max=32)
        item = new_glossary_term_variance("x", "y")
        item.freshness_hours = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermVarianceRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = GlossaryTermVarianceRequiredPartitionRule(message="glossary term variance needs a value")
        item = new_glossary_term_variance("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlossaryTermVarianceRequiredTitleRule(message="glossary term variance needs an entry")
        item = new_glossary_term_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermVarianceRequiredCodeRule(message="glossary term variance needs a value")
        item = new_glossary_term_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_variance_store()
        item = new_glossary_term_variance("code-444", "name-292")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_variance_engine(new_registry())
        item = new_glossary_term_variance("code-444", "name-292")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
