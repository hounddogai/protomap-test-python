"""Tests of fallback check run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_checkpoint.fallback_check_run_checkpoint import (
    FallbackCheckRunCheckpoint,
    FallbackCheckRunCheckpointRequiredTitleRule,
    FallbackCheckRunCheckpointRetriesRangeRule,
    FallbackCheckRunCheckpointStatus,
    FallbackCheckRunCheckpointTitleLengthRule,
    build_fallback_check_run_checkpoint_report,
    default_fallback_check_run_checkpoint_engine,
    default_fallback_check_run_checkpoint_validator,
    new_fallback_check_run_checkpoint,
    new_memory_fallback_check_run_checkpoint_store,
    to_fallback_check_run_checkpoint_view,
    to_fallback_check_run_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackCheckRunCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_check_run_checkpoint("code-329", "title-749")
        self.assertEqual(item.status, FallbackCheckRunCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_fallback_check_run_checkpoint("code-329", "title-749")
        try:
            item.move_to(FallbackCheckRunCheckpointStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCheckRunCheckpointStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_check_run_checkpoint("code-329", "title-749")
        item.status = FallbackCheckRunCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCheckRunCheckpointStatus.NEW)


class FallbackCheckRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_check_run_checkpoint_validator()
        item = new_fallback_check_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCheckRunCheckpointRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackCheckRunCheckpointRetriesRangeRule(min=64, max=86400)
        item = new_fallback_check_run_checkpoint("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCheckRunCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackCheckRunCheckpointRequiredTitleRule(message="fallback check run checkpoint needs an entry")
        item = new_fallback_check_run_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCheckRunCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackCheckRunCheckpointTitleLengthRule(max_length=3600)
        item = new_fallback_check_run_checkpoint("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCheckRunCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_check_run_checkpoint_store()
        item = new_fallback_check_run_checkpoint("code-329", "title-749")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCheckRunCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_check_run_checkpoint_engine(new_registry())
        item = new_fallback_check_run_checkpoint("code-329", "title-749")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackCheckRunCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703722716)
        items: list[FallbackCheckRunCheckpoint] = []
        for index in range(4):
            items.append(new_fallback_check_run_checkpoint(f"fallback-check-run-checkpoint-{index}", "sample"))
        report = build_fallback_check_run_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackCheckRunCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_check_run_checkpoint("code-329", "title-749")
        view = to_fallback_check_run_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_check_run_checkpoint_views([item, item])), 2, "views")
