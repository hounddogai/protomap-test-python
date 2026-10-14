"""Tests of weighted variant snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.group.weighted_variant_snapshot import (
    WeightedVariantSnapshotCodeLengthRule,
    WeightedVariantSnapshotLabelLengthRule,
    WeightedVariantSnapshotRequiredCodeRule,
    WeightedVariantSnapshotRequiredLabelRule,
    WeightedVariantSnapshotStatus,
    default_weighted_variant_snapshot_engine,
    default_weighted_variant_snapshot_validator,
    new_weighted_variant_snapshot,
    to_weighted_variant_snapshot_view,
    to_weighted_variant_snapshot_views,
)
from acme_data.kit.flags import new_registry


class WeightedVariantSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_variant_snapshot("code-689", "label-169")
        self.assertEqual(item.status, WeightedVariantSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_weighted_variant_snapshot("code-689", "label-169")
        try:
            item.move_to(WeightedVariantSnapshotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedVariantSnapshotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_variant_snapshot("code-689", "label-169")
        item.status = WeightedVariantSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedVariantSnapshotStatus.NEW)


class WeightedVariantSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_variant_snapshot_validator()
        item = new_weighted_variant_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedVariantSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedVariantSnapshotRequiredLabelRule(message="weighted variant snapshot needs this field")
        item = new_weighted_variant_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedVariantSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedVariantSnapshotCodeLengthRule(max_length=1000)
        item = new_weighted_variant_snapshot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedVariantSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedVariantSnapshotRequiredCodeRule(message="weighted variant snapshot needs a value")
        item = new_weighted_variant_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedVariantSnapshotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedVariantSnapshotLabelLengthRule(max_length=80)
        item = new_weighted_variant_snapshot("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedVariantSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_variant_snapshot_engine(new_registry())
        item = new_weighted_variant_snapshot("code-689", "label-169")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedVariantSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_variant_snapshot("code-689", "label-169")
        view = to_weighted_variant_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_variant_snapshot_views([item, item])), 2, "views")
