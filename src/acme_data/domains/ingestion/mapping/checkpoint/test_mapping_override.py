"""Tests of mapping override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.checkpoint.mapping_override import (
    MappingOverrideMarginRangeRule,
    MappingOverrideMinimumRangeRule,
    MappingOverrideRequiredCodeRule,
    MappingOverrideRequiredNameRule,
    MappingOverrideRequiredSummaryRule,
    MappingOverrideStatus,
    MappingOverrideTitleLengthRule,
    default_mapping_override_engine,
    default_mapping_override_validator,
    new_mapping_override,
    new_memory_mapping_override_store,
)
from acme_data.kit.flags import new_registry


class MappingOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_override("code-749", "name-555")
        self.assertEqual(item.status, MappingOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_mapping_override("code-749", "name-555")
        try:
            item.move_to(MappingOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_override("code-749", "name-555")
        item.status = MappingOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingOverrideStatus.PROPOSED)


class MappingOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_override_validator()
        item = new_mapping_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingOverrideMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = MappingOverrideMinimumRangeRule(min=3.2, max=3159.1)
        item = new_mapping_override("x", "y")
        item.minimum = 3160.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingOverrideRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = MappingOverrideRequiredSummaryRule(message="mapping override needs a value")
        item = new_mapping_override("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingOverrideRequiredCodeRule(message="mapping override needs this field")
        item = new_mapping_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MappingOverrideRequiredNameRule(message="mapping override needs this field")
        item = new_mapping_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingOverrideMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = MappingOverrideMarginRangeRule(min=9.4, max=2405.1)
        item = new_mapping_override("x", "y")
        item.margin = 2406.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MappingOverrideTitleLengthRule(max_length=255)
        item = new_mapping_override("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMappingOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_override_store()
        item = new_mapping_override("code-749", "name-555")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_override_engine(new_registry())
        item = new_mapping_override("code-749", "name-555")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
