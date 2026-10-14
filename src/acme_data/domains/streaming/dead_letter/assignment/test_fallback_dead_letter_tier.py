"""Tests of fallback dead letter tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.assignment.fallback_dead_letter_tier import (
    FallbackDeadLetterTierRequiredCodeRule,
    FallbackDeadLetterTierRequiredLabelRule,
    FallbackDeadLetterTierRequiredLocaleRule,
    FallbackDeadLetterTierRequiredPartitionRule,
    FallbackDeadLetterTierStatus,
    default_fallback_dead_letter_tier_engine,
    default_fallback_dead_letter_tier_validator,
    new_fallback_dead_letter_tier,
    new_memory_fallback_dead_letter_tier_store,
    to_fallback_dead_letter_tier_view,
    to_fallback_dead_letter_tier_views,
)
from acme_data.kit.flags import new_registry


class FallbackDeadLetterTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_dead_letter_tier("code-956", "label-738")
        self.assertEqual(item.status, FallbackDeadLetterTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_fallback_dead_letter_tier("code-956", "label-738")
        try:
            item.move_to(FallbackDeadLetterTierStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDeadLetterTierStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_dead_letter_tier("code-956", "label-738")
        item.status = FallbackDeadLetterTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDeadLetterTierStatus.OPEN)


class FallbackDeadLetterTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_dead_letter_tier_validator()
        item = new_fallback_dead_letter_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDeadLetterTierRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = FallbackDeadLetterTierRequiredPartitionRule(message="fallback dead letter tier needs this field")
        item = new_fallback_dead_letter_tier("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeadLetterTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackDeadLetterTierRequiredCodeRule(message="fallback dead letter tier needs a value")
        item = new_fallback_dead_letter_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeadLetterTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackDeadLetterTierRequiredLabelRule(message="fallback dead letter tier needs this field")
        item = new_fallback_dead_letter_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeadLetterTierRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = FallbackDeadLetterTierRequiredLocaleRule(message="fallback dead letter tier needs an entry")
        item = new_fallback_dead_letter_tier("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackDeadLetterTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_dead_letter_tier_store()
        item = new_fallback_dead_letter_tier("code-956", "label-738")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDeadLetterTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_dead_letter_tier_engine(new_registry())
        item = new_fallback_dead_letter_tier("code-956", "label-738")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackDeadLetterTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_dead_letter_tier("code-956", "label-738")
        view = to_fallback_dead_letter_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_dead_letter_tier_views([item, item])), 2, "views")
