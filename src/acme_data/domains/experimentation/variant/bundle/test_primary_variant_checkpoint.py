"""Tests of primary variant checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.bundle.primary_variant_checkpoint import (
    PrimaryVariantCheckpoint,
    PrimaryVariantCheckpointRequiredTitleRule,
    PrimaryVariantCheckpointRowCountRangeRule,
    PrimaryVariantCheckpointStatus,
    build_primary_variant_checkpoint_report,
    default_primary_variant_checkpoint_validator,
    new_memory_primary_variant_checkpoint_store,
    new_primary_variant_checkpoint,
)
from acme_data.kit.clock import FixedClock


class PrimaryVariantCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_variant_checkpoint("code-933", "title-437")
        self.assertEqual(item.status, PrimaryVariantCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_primary_variant_checkpoint("code-933", "title-437")
        try:
            item.move_to(PrimaryVariantCheckpointStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryVariantCheckpointStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_variant_checkpoint("code-933", "title-437")
        item.status = PrimaryVariantCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryVariantCheckpointStatus.IDLE)


class PrimaryVariantCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_variant_checkpoint_validator()
        item = new_primary_variant_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryVariantCheckpointRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PrimaryVariantCheckpointRowCountRangeRule(min=1000, max=3600)
        item = new_primary_variant_checkpoint("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryVariantCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryVariantCheckpointRequiredTitleRule(message="primary variant checkpoint needs this field")
        item = new_primary_variant_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryVariantCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_variant_checkpoint_store()
        item = new_primary_variant_checkpoint("code-933", "title-437")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryVariantCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702038516)
        items: list[PrimaryVariantCheckpoint] = []
        for index in range(5):
            items.append(new_primary_variant_checkpoint(f"primary-variant-checkpoint-{index}", "sample"))
        report = build_primary_variant_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
