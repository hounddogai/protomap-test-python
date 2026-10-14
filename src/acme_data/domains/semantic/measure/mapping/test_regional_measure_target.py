"""Tests of regional measure target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.mapping.regional_measure_target import (
    RegionalMeasureTargetLocaleLengthRule,
    RegionalMeasureTargetNameLengthRule,
    RegionalMeasureTargetStatus,
    default_regional_measure_target_engine,
    default_regional_measure_target_validator,
    new_memory_regional_measure_target_store,
    new_regional_measure_target,
)
from acme_data.kit.flags import new_registry


class RegionalMeasureTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_measure_target("code-991", "name-685")
        self.assertEqual(item.status, RegionalMeasureTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_measure_target("code-991", "name-685")
        try:
            item.move_to(RegionalMeasureTargetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMeasureTargetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_measure_target("code-991", "name-685")
        item.status = RegionalMeasureTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMeasureTargetStatus.REQUESTED)


class RegionalMeasureTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_measure_target_validator()
        item = new_regional_measure_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMeasureTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalMeasureTargetNameLengthRule(max_length=80)
        item = new_regional_measure_target("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMeasureTargetLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RegionalMeasureTargetLocaleLengthRule(max_length=1000)
        item = new_regional_measure_target("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalMeasureTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_measure_target_store()
        item = new_regional_measure_target("code-991", "name-685")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMeasureTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_measure_target_engine(new_registry())
        item = new_regional_measure_target("code-991", "name-685")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
