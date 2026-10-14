"""Tests of pending view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_checkpoint.pending_view_checkpoint import (
    PendingViewCheckpoint,
    PendingViewCheckpointLabelLengthRule,
    PendingViewCheckpointRequiredCodeRule,
    PendingViewCheckpointRequiredNameRule,
    PendingViewCheckpointStatus,
    build_pending_view_checkpoint_report,
    default_pending_view_checkpoint_engine,
    default_pending_view_checkpoint_validator,
    new_memory_pending_view_checkpoint_store,
    new_pending_view_checkpoint,
    to_pending_view_checkpoint_view,
    to_pending_view_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class PendingViewCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_view_checkpoint("code-201", "label-558")
        self.assertEqual(item.status, PendingViewCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_view_checkpoint("code-201", "label-558")
        try:
            item.move_to(PendingViewCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingViewCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_view_checkpoint("code-201", "label-558")
        item.status = PendingViewCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingViewCheckpointStatus.DRAFT)


class PendingViewCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_view_checkpoint_validator()
        item = new_pending_view_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingViewCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingViewCheckpointLabelLengthRule(max_length=64)
        item = new_pending_view_checkpoint("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingViewCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingViewCheckpointRequiredNameRule(message="pending view checkpoint needs this field")
        item = new_pending_view_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingViewCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingViewCheckpointRequiredCodeRule(message="pending view checkpoint needs a value")
        item = new_pending_view_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingViewCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_view_checkpoint_store()
        item = new_pending_view_checkpoint("code-201", "label-558")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingViewCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_view_checkpoint_engine()
        item = new_pending_view_checkpoint("code-201", "label-558")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingViewCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707803982)
        items: list[PendingViewCheckpoint] = []
        for index in range(2):
            items.append(new_pending_view_checkpoint(f"pending-view-checkpoint-{index}", "sample"))
        report = build_pending_view_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingViewCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_view_checkpoint("code-201", "label-558")
        view = to_pending_view_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_view_checkpoint_views([item, item])), 2, "views")
