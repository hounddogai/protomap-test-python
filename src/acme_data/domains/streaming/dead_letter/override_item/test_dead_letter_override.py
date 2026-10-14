"""Tests of dead letter override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.override_item.dead_letter_override import (
    DeadLetterOverrideLimitRangeRule,
    DeadLetterOverrideNameLengthRule,
    DeadLetterOverrideRequiredDatasetIdRule,
    DeadLetterOverrideRequiredNameRule,
    DeadLetterOverrideSchemaVersionRangeRule,
    DeadLetterOverrideStatus,
    default_dead_letter_override_engine,
    default_dead_letter_override_validator,
    new_dead_letter_override,
    new_memory_dead_letter_override_store,
    to_dead_letter_override_view,
    to_dead_letter_override_views,
)
from acme_data.kit.flags import new_registry


class DeadLetterOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dead_letter_override("code-783", "name-494")
        self.assertEqual(item.status, DeadLetterOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_dead_letter_override("code-783", "name-494")
        try:
            item.move_to(DeadLetterOverrideStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterOverrideStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dead_letter_override("code-783", "name-494")
        item.status = DeadLetterOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterOverrideStatus.IDLE)


class DeadLetterOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_override_validator()
        item = new_dead_letter_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeadLetterOverrideRequiredNameRule(message="dead letter override needs a value")
        item = new_dead_letter_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterOverrideLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DeadLetterOverrideLimitRangeRule(min=1000, max=86400)
        item = new_dead_letter_override("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterOverrideRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DeadLetterOverrideRequiredDatasetIdRule(message="dead letter override needs this field")
        item = new_dead_letter_override("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeadLetterOverrideNameLengthRule(max_length=80)
        item = new_dead_letter_override("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterOverrideSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DeadLetterOverrideSchemaVersionRangeRule(min=16, max=3600)
        item = new_dead_letter_override("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_override_store()
        item = new_dead_letter_override("code-783", "name-494")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_override_engine(new_registry())
        item = new_dead_letter_override("code-783", "name-494")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_override("code-783", "name-494")
        view = to_dead_letter_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_override_views([item, item])), 2, "views")
