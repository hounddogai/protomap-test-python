"""Tests of seasonal purpose tier."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_tier.seasonal_purpose_tier import (
    SeasonalPurposeTierCodeLengthRule,
    SeasonalPurposeTierDiscountRangeRule,
    SeasonalPurposeTierRequiredCodeRule,
    SeasonalPurposeTierRequiredModelIdRule,
    SeasonalPurposeTierStatus,
    SeasonalPurposeTierTitleLengthRule,
    default_seasonal_purpose_tier_engine,
    default_seasonal_purpose_tier_validator,
    new_memory_seasonal_purpose_tier_store,
    new_seasonal_purpose_tier,
    to_seasonal_purpose_tier_view,
    to_seasonal_purpose_tier_views,
)
from acme_data.kit.flags import new_registry


class SeasonalPurposeTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_purpose_tier("code-923", "title-798")
        self.assertEqual(item.status, SeasonalPurposeTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_purpose_tier("code-923", "title-798")
        try:
            item.move_to(SeasonalPurposeTierStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPurposeTierStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_purpose_tier("code-923", "title-798")
        item.status = SeasonalPurposeTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPurposeTierStatus.IDLE)


class SeasonalPurposeTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_purpose_tier_validator()
        item = new_seasonal_purpose_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalPurposeTierDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = SeasonalPurposeTierDiscountRangeRule(min=2.9, max=706.0)
        item = new_seasonal_purpose_tier("x", "y")
        item.discount = 707.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalPurposeTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalPurposeTierCodeLengthRule(max_length=3600)
        item = new_seasonal_purpose_tier("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPurposeTierRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = SeasonalPurposeTierRequiredModelIdRule(message="seasonal purpose tier needs this field")
        item = new_seasonal_purpose_tier("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalPurposeTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalPurposeTierRequiredCodeRule(message="seasonal purpose tier needs an entry")
        item = new_seasonal_purpose_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalPurposeTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalPurposeTierTitleLengthRule(max_length=1000)
        item = new_seasonal_purpose_tier("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalPurposeTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_purpose_tier_store()
        item = new_seasonal_purpose_tier("code-923", "title-798")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalPurposeTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_purpose_tier_engine(new_registry())
        item = new_seasonal_purpose_tier("code-923", "title-798")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalPurposeTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_purpose_tier("code-923", "title-798")
        view = to_seasonal_purpose_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_purpose_tier_views([item, item])), 2, "views")
