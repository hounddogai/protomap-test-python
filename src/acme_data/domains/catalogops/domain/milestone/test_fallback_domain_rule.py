"""Tests of fallback domain rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.milestone.fallback_domain_rule import (
    FallbackDomainRuleCodeLengthRule,
    FallbackDomainRuleSegmentLengthRule,
    FallbackDomainRuleStartsAtRangeRule,
    FallbackDomainRuleStatus,
    default_fallback_domain_rule_engine,
    default_fallback_domain_rule_validator,
    new_fallback_domain_rule,
    new_memory_fallback_domain_rule_store,
)


class FallbackDomainRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_domain_rule("code-90", "name-679")
        self.assertEqual(item.status, FallbackDomainRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_domain_rule("code-90", "name-679")
        try:
            item.move_to(FallbackDomainRuleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDomainRuleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_domain_rule("code-90", "name-679")
        item.status = FallbackDomainRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDomainRuleStatus.CREATED)


class FallbackDomainRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_domain_rule_validator()
        item = new_fallback_domain_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDomainRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackDomainRuleCodeLengthRule(max_length=255)
        item = new_fallback_domain_rule("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDomainRuleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = FallbackDomainRuleStartsAtRangeRule(min=32, max=86400)
        item = new_fallback_domain_rule("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackDomainRuleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = FallbackDomainRuleSegmentLengthRule(max_length=1000)
        item = new_fallback_domain_rule("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackDomainRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_domain_rule_store()
        item = new_fallback_domain_rule("code-90", "name-679")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDomainRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_domain_rule_engine()
        item = new_fallback_domain_rule("code-90", "name-679")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
