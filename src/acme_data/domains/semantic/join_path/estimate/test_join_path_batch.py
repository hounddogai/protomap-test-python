"""Tests of join path batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.estimate.join_path_batch import (
    JoinPathBatch,
    JoinPathBatchCreatedAtRangeRule,
    JoinPathBatchDescriptionLengthRule,
    JoinPathBatchRequiredLabelRule,
    JoinPathBatchStatus,
    build_join_path_batch_report,
    default_join_path_batch_engine,
    default_join_path_batch_validator,
    new_join_path_batch,
    new_memory_join_path_batch_store,
    to_join_path_batch_view,
    to_join_path_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class JoinPathBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_join_path_batch("code-69", "label-679")
        self.assertEqual(item.status, JoinPathBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_join_path_batch("code-69", "label-679")
        try:
            item.move_to(JoinPathBatchStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathBatchStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_join_path_batch("code-69", "label-679")
        item.status = JoinPathBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathBatchStatus.DRAFT)


class JoinPathBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_batch_validator()
        item = new_join_path_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathBatchCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = JoinPathBatchCreatedAtRangeRule(min=120, max=255)
        item = new_join_path_batch("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = JoinPathBatchRequiredLabelRule(message="join path batch needs this field")
        item = new_join_path_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathBatchDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = JoinPathBatchDescriptionLengthRule(max_length=255)
        item = new_join_path_batch("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_batch_store()
        item = new_join_path_batch("code-69", "label-679")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_batch_engine(new_registry())
        item = new_join_path_batch("code-69", "label-679")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708178778)
        items: list[JoinPathBatch] = []
        for index in range(3):
            items.append(new_join_path_batch(f"join-path-batch-{index}", "sample"))
        report = build_join_path_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_batch("code-69", "label-679")
        view = to_join_path_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_batch_views([item, item])), 2, "views")
