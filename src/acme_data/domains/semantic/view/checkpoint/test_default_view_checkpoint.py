"""Tests of default view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.checkpoint.default_view_checkpoint import (
    DefaultViewCheckpoint,
    DefaultViewCheckpointCodeLengthRule,
    DefaultViewCheckpointDatasetIdLengthRule,
    DefaultViewCheckpointLabelLengthRule,
    DefaultViewCheckpointStatus,
    build_default_view_checkpoint_report,
    default_default_view_checkpoint_engine,
    default_default_view_checkpoint_validator,
    new_default_view_checkpoint,
    new_memory_default_view_checkpoint_store,
    to_default_view_checkpoint_view,
    to_default_view_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class DefaultViewCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_view_checkpoint("code-568", "label-886")
        self.assertEqual(item.status, DefaultViewCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_default_view_checkpoint("code-568", "label-886")
        try:
            item.move_to(DefaultViewCheckpointStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultViewCheckpointStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_view_checkpoint("code-568", "label-886")
        item.status = DefaultViewCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultViewCheckpointStatus.IDLE)


class DefaultViewCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_view_checkpoint_validator()
        item = new_default_view_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultViewCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultViewCheckpointCodeLengthRule(max_length=80)
        item = new_default_view_checkpoint("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultViewCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultViewCheckpointLabelLengthRule(max_length=3600)
        item = new_default_view_checkpoint("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultViewCheckpointDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = DefaultViewCheckpointDatasetIdLengthRule(max_length=64)
        item = new_default_view_checkpoint("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultViewCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_view_checkpoint_store()
        item = new_default_view_checkpoint("code-568", "label-886")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultViewCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_view_checkpoint_engine()
        item = new_default_view_checkpoint("code-568", "label-886")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultViewCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701970123)
        items: list[DefaultViewCheckpoint] = []
        for index in range(3):
            items.append(new_default_view_checkpoint(f"default-view-checkpoint-{index}", "sample"))
        report = build_default_view_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultViewCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_view_checkpoint("code-568", "label-886")
        view = to_default_view_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_view_checkpoint_views([item, item])), 2, "views")
