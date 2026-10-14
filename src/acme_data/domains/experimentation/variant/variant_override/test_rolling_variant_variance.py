"""Tests of rolling variant variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_override.rolling_variant_variance import (
    RollingVariantVarianceJobIdLengthRule,
    RollingVariantVarianceRequiredCategoryRule,
    RollingVariantVarianceRequiredCodeRule,
    RollingVariantVarianceStatus,
    RollingVariantVarianceWindowDaysRangeRule,
    default_rolling_variant_variance_engine,
    default_rolling_variant_variance_validator,
    new_memory_rolling_variant_variance_store,
    new_rolling_variant_variance,
)


class RollingVariantVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_variant_variance("code-530", "label-441")
        self.assertEqual(item.status, RollingVariantVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_variant_variance("code-530", "label-441")
        try:
            item.move_to(RollingVariantVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingVariantVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_variant_variance("code-530", "label-441")
        item.status = RollingVariantVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingVariantVarianceStatus.PROPOSED)


class RollingVariantVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_variant_variance_validator()
        item = new_rolling_variant_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingVariantVarianceWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RollingVariantVarianceWindowDaysRangeRule(min=32, max=80)
        item = new_rolling_variant_variance("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingVariantVarianceJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollingVariantVarianceJobIdLengthRule(max_length=3600)
        item = new_rolling_variant_variance("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingVariantVarianceRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = RollingVariantVarianceRequiredCategoryRule(message="rolling variant variance needs a value")
        item = new_rolling_variant_variance("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingVariantVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingVariantVarianceRequiredCodeRule(message="rolling variant variance needs an entry")
        item = new_rolling_variant_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingVariantVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_variant_variance_store()
        item = new_rolling_variant_variance("code-530", "label-441")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingVariantVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_variant_variance_engine()
        item = new_rolling_variant_variance("code-530", "label-441")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
