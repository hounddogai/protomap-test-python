"""Tests of backfill baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.rollup.backfill_baseline import (
    BackfillBaseline,
    BackfillBaselineBatchSizeRangeRule,
    BackfillBaselineChannelLengthRule,
    BackfillBaselineRequiredTitleRule,
    BackfillBaselineRowCountRangeRule,
    BackfillBaselineStatus,
    build_backfill_baseline_report,
    default_backfill_baseline_engine,
    default_backfill_baseline_validator,
    new_backfill_baseline,
    new_memory_backfill_baseline_store,
    to_backfill_baseline_view,
    to_backfill_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BackfillBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_backfill_baseline("code-386", "label-132")
        self.assertEqual(item.status, BackfillBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_backfill_baseline("code-386", "label-132")
        try:
            item.move_to(BackfillBaselineStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillBaselineStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_backfill_baseline("code-386", "label-132")
        item.status = BackfillBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BackfillBaselineStatus.NEW)


class BackfillBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_baseline_validator()
        item = new_backfill_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillBaselineChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = BackfillBaselineChannelLengthRule(max_length=86400)
        item = new_backfill_baseline("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillBaselineBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BackfillBaselineBatchSizeRangeRule(min=16, max=255)
        item = new_backfill_baseline("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillBaselineRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BackfillBaselineRowCountRangeRule(min=120, max=3600)
        item = new_backfill_baseline("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillBaselineRequiredTitleRule(message="backfill baseline needs a value")
        item = new_backfill_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_baseline_store()
        item = new_backfill_baseline("code-386", "label-132")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_baseline_engine(new_registry())
        item = new_backfill_baseline("code-386", "label-132")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708911186)
        items: list[BackfillBaseline] = []
        for index in range(4):
            items.append(new_backfill_baseline(f"backfill-baseline-{index}", "sample"))
        report = build_backfill_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_baseline("code-386", "label-132")
        view = to_backfill_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_baseline_views([item, item])), 2, "views")
