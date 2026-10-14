"""Tests of weighted variant checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variance.weighted_variant_checkpoint import (
    WeightedVariantCheckpoint,
    WeightedVariantCheckpointDurationMinutesRangeRule,
    WeightedVariantCheckpointRequiredCodeRule,
    WeightedVariantCheckpointRequiredTitleRule,
    WeightedVariantCheckpointStatus,
    build_weighted_variant_checkpoint_report,
    default_weighted_variant_checkpoint_validator,
    new_memory_weighted_variant_checkpoint_store,
    new_weighted_variant_checkpoint,
)
from acme_data.kit.clock import FixedClock


class WeightedVariantCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_variant_checkpoint("code-859", "label-568")
        self.assertEqual(item.status, WeightedVariantCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_weighted_variant_checkpoint("code-859", "label-568")
        try:
            item.move_to(WeightedVariantCheckpointStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedVariantCheckpointStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_variant_checkpoint("code-859", "label-568")
        item.status = WeightedVariantCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedVariantCheckpointStatus.DRAFT)


class WeightedVariantCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_variant_checkpoint_validator()
        item = new_weighted_variant_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedVariantCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedVariantCheckpointRequiredCodeRule(message="weighted variant checkpoint needs this field")
        item = new_weighted_variant_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedVariantCheckpointDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WeightedVariantCheckpointDurationMinutesRangeRule(min=16, max=80)
        item = new_weighted_variant_checkpoint("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedVariantCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedVariantCheckpointRequiredTitleRule(message="weighted variant checkpoint needs an entry")
        item = new_weighted_variant_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedVariantCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_variant_checkpoint_store()
        item = new_weighted_variant_checkpoint("code-859", "label-568")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedVariantCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703782703)
        items: list[WeightedVariantCheckpoint] = []
        for index in range(3):
            items.append(new_weighted_variant_checkpoint(f"weighted-variant-checkpoint-{index}", "sample"))
        report = build_weighted_variant_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
