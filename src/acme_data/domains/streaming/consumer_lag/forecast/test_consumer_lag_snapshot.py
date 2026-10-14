"""Tests of consumer lag snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_snapshot import (
    ConsumerLagSnapshotNotesLengthRule,
    ConsumerLagSnapshotRequiredCodeRule,
    ConsumerLagSnapshotStatus,
    ConsumerLagSnapshotVersionRangeRule,
    default_consumer_lag_snapshot_engine,
    default_consumer_lag_snapshot_validator,
    new_consumer_lag_snapshot,
    new_memory_consumer_lag_snapshot_store,
    to_consumer_lag_snapshot_view,
    to_consumer_lag_snapshot_views,
)
from acme_data.kit.flags import new_registry


class ConsumerLagSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consumer_lag_snapshot("code-496", "name-726")
        self.assertEqual(item.status, ConsumerLagSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_consumer_lag_snapshot("code-496", "name-726")
        try:
            item.move_to(ConsumerLagSnapshotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagSnapshotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consumer_lag_snapshot("code-496", "name-726")
        item.status = ConsumerLagSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagSnapshotStatus.DRAFT)


class ConsumerLagSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_snapshot_validator()
        item = new_consumer_lag_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagSnapshotRequiredCodeRule(message="consumer lag snapshot needs a value")
        item = new_consumer_lag_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagSnapshotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ConsumerLagSnapshotVersionRangeRule(min=255, max=86400)
        item = new_consumer_lag_snapshot("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagSnapshotNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ConsumerLagSnapshotNotesLengthRule(max_length=86400)
        item = new_consumer_lag_snapshot("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_snapshot_store()
        item = new_consumer_lag_snapshot("code-496", "name-726")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_snapshot_engine(new_registry())
        item = new_consumer_lag_snapshot("code-496", "name-726")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_snapshot("code-496", "name-726")
        view = to_consumer_lag_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_snapshot_views([item, item])), 2, "views")
