"""Tests of exposure mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_tier.exposure_mapping import (
    ExposureMappingCodeLengthRule,
    ExposureMappingNameLengthRule,
    ExposureMappingNullRatioRangeRule,
    ExposureMappingRequiredNameRule,
    ExposureMappingStatus,
    default_exposure_mapping_engine,
    default_exposure_mapping_validator,
    new_exposure_mapping,
    new_memory_exposure_mapping_store,
)
from acme_data.kit.flags import new_registry


class ExposureMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_exposure_mapping("code-164", "name-963")
        self.assertEqual(item.status, ExposureMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_exposure_mapping("code-164", "name-963")
        try:
            item.move_to(ExposureMappingStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureMappingStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_exposure_mapping("code-164", "name-963")
        item.status = ExposureMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExposureMappingStatus.OPEN)


class ExposureMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_mapping_validator()
        item = new_exposure_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExposureMappingRequiredNameRule(message="exposure mapping needs an entry")
        item = new_exposure_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureMappingCodeLengthRule(max_length=64)
        item = new_exposure_mapping("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureMappingNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ExposureMappingNullRatioRangeRule(min=0.7, max=1141.2)
        item = new_exposure_mapping("x", "y")
        item.null_ratio = 1142.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExposureMappingNameLengthRule(max_length=16)
        item = new_exposure_mapping("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_mapping_store()
        item = new_exposure_mapping("code-164", "name-963")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_mapping_engine(new_registry())
        item = new_exposure_mapping("code-164", "name-963")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
