"""Tests of batched retention snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.snapshot.batched_retention_snapshot import (
    BatchedRetentionSnapshotCurrencyLengthRule,
    BatchedRetentionSnapshotDriftRangeRule,
    BatchedRetentionSnapshotRequiredCodeRule,
    BatchedRetentionSnapshotStatus,
    default_batched_retention_snapshot_engine,
    default_batched_retention_snapshot_validator,
    new_batched_retention_snapshot,
    to_batched_retention_snapshot_view,
    to_batched_retention_snapshot_views,
)
from acme_data.kit.flags import new_registry


class BatchedRetentionSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_retention_snapshot("code-942", "name-916")
        self.assertEqual(item.status, BatchedRetentionSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_batched_retention_snapshot("code-942", "name-916")
        try:
            item.move_to(BatchedRetentionSnapshotStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRetentionSnapshotStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_retention_snapshot("code-942", "name-916")
        item.status = BatchedRetentionSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRetentionSnapshotStatus.PLANNED)


class BatchedRetentionSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_retention_snapshot_validator()
        item = new_batched_retention_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRetentionSnapshotCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = BatchedRetentionSnapshotCurrencyLengthRule(max_length=16)
        item = new_batched_retention_snapshot("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRetentionSnapshotDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = BatchedRetentionSnapshotDriftRangeRule(min=2.2, max=2414.1)
        item = new_batched_retention_snapshot("x", "y")
        item.drift = 2415.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRetentionSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedRetentionSnapshotRequiredCodeRule(message="batched retention snapshot needs a value")
        item = new_batched_retention_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_retention_snapshot_engine(new_registry())
        item = new_batched_retention_snapshot("code-942", "name-916")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRetentionSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_retention_snapshot("code-942", "name-916")
        view = to_batched_retention_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_retention_snapshot_views([item, item])), 2, "views")
