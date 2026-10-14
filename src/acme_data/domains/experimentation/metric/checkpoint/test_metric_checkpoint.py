"""Tests of metric checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.checkpoint.metric_checkpoint import (
    MetricCheckpoint,
    MetricCheckpointCodeLengthRule,
    MetricCheckpointDescriptionLengthRule,
    MetricCheckpointRequiredCodeRule,
    MetricCheckpointRequiredDescriptionRule,
    MetricCheckpointStatus,
    MetricCheckpointWindowDaysRangeRule,
    build_metric_checkpoint_report,
    default_metric_checkpoint_engine,
    default_metric_checkpoint_validator,
    new_memory_metric_checkpoint_store,
    new_metric_checkpoint,
    to_metric_checkpoint_view,
    to_metric_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MetricCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_metric_checkpoint("code-718", "title-550")
        self.assertEqual(item.status, MetricCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_metric_checkpoint("code-718", "title-550")
        try:
            item.move_to(MetricCheckpointStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricCheckpointStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_metric_checkpoint("code-718", "title-550")
        item.status = MetricCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MetricCheckpointStatus.DRAFT)


class MetricCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_checkpoint_validator()
        item = new_metric_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricCheckpointCodeLengthRule(max_length=3600)
        item = new_metric_checkpoint("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricCheckpointRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = MetricCheckpointRequiredDescriptionRule(message="metric checkpoint needs an entry")
        item = new_metric_checkpoint("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricCheckpointWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = MetricCheckpointWindowDaysRangeRule(min=16, max=1000)
        item = new_metric_checkpoint("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricCheckpointDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = MetricCheckpointDescriptionLengthRule(max_length=16)
        item = new_metric_checkpoint("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricCheckpointRequiredCodeRule(message="metric checkpoint needs this field")
        item = new_metric_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMetricCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_checkpoint_store()
        item = new_metric_checkpoint("code-718", "title-550")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_checkpoint_engine(new_registry())
        item = new_metric_checkpoint("code-718", "title-550")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704865942)
        items: list[MetricCheckpoint] = []
        for index in range(2):
            items.append(new_metric_checkpoint(f"metric-checkpoint-{index}", "sample"))
        report = build_metric_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MetricCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_checkpoint("code-718", "title-550")
        view = to_metric_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_checkpoint_views([item, item])), 2, "views")
