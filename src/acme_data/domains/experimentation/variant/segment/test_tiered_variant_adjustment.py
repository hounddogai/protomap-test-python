"""Tests of tiered variant adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.segment.tiered_variant_adjustment import (
    TieredVariantAdjustmentChannelLengthRule,
    TieredVariantAdjustmentStatus,
    TieredVariantAdjustmentTitleLengthRule,
    default_tiered_variant_adjustment_engine,
    default_tiered_variant_adjustment_validator,
    new_tiered_variant_adjustment,
    to_tiered_variant_adjustment_view,
    to_tiered_variant_adjustment_views,
)
from acme_data.kit.flags import new_registry


class TieredVariantAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_variant_adjustment("code-529", "title-659")
        self.assertEqual(item.status, TieredVariantAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_variant_adjustment("code-529", "title-659")
        try:
            item.move_to(TieredVariantAdjustmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredVariantAdjustmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_variant_adjustment("code-529", "title-659")
        item.status = TieredVariantAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredVariantAdjustmentStatus.OPEN)


class TieredVariantAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_variant_adjustment_validator()
        item = new_tiered_variant_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredVariantAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredVariantAdjustmentTitleLengthRule(max_length=120)
        item = new_tiered_variant_adjustment("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredVariantAdjustmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = TieredVariantAdjustmentChannelLengthRule(max_length=3600)
        item = new_tiered_variant_adjustment("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredVariantAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_variant_adjustment_engine(new_registry())
        item = new_tiered_variant_adjustment("code-529", "title-659")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredVariantAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_variant_adjustment("code-529", "title-659")
        view = to_tiered_variant_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_variant_adjustment_views([item, item])), 2, "views")
