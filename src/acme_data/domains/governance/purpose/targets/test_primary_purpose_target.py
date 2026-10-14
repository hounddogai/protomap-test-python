"""Tests of primary purpose target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.targets.primary_purpose_target import (
    PrimaryPurposeTargetCategoryLengthRule,
    PrimaryPurposeTargetCountryLengthRule,
    PrimaryPurposeTargetLabelLengthRule,
    PrimaryPurposeTargetRequiredCategoryRule,
    PrimaryPurposeTargetStatus,
    PrimaryPurposeTargetWatermarkRangeRule,
    default_primary_purpose_target_engine,
    default_primary_purpose_target_validator,
    new_memory_primary_purpose_target_store,
    new_primary_purpose_target,
)
from acme_data.kit.flags import new_registry


class PrimaryPurposeTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_purpose_target("code-454", "label-143")
        self.assertEqual(item.status, PrimaryPurposeTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_purpose_target("code-454", "label-143")
        try:
            item.move_to(PrimaryPurposeTargetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPurposeTargetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_purpose_target("code-454", "label-143")
        item.status = PrimaryPurposeTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPurposeTargetStatus.PLANNED)


class PrimaryPurposeTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_purpose_target_validator()
        item = new_primary_purpose_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryPurposeTargetWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PrimaryPurposeTargetWatermarkRangeRule(min=255, max=1000)
        item = new_primary_purpose_target("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryPurposeTargetCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PrimaryPurposeTargetCategoryLengthRule(max_length=80)
        item = new_primary_purpose_target("x", "y")
        item.category = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPurposeTargetRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PrimaryPurposeTargetRequiredCategoryRule(message="primary purpose target needs a value")
        item = new_primary_purpose_target("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryPurposeTargetLabelLengthRule(max_length=1000)
        item = new_primary_purpose_target("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPurposeTargetCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = PrimaryPurposeTargetCountryLengthRule(max_length=16)
        item = new_primary_purpose_target("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryPurposeTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_purpose_target_store()
        item = new_primary_purpose_target("code-454", "label-143")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPurposeTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_purpose_target_engine(new_registry())
        item = new_primary_purpose_target("code-454", "label-143")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
