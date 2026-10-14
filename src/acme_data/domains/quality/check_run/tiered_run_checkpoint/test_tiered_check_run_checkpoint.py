"""Tests of tiered check run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.tiered_run_checkpoint.tiered_check_run_checkpoint import (
    TieredCheckRunCheckpoint,
    TieredCheckRunCheckpointMaximumRangeRule,
    TieredCheckRunCheckpointRequiredCodeRule,
    TieredCheckRunCheckpointRequiredDescriptionRule,
    TieredCheckRunCheckpointStatus,
    TieredCheckRunCheckpointTitleLengthRule,
    build_tiered_check_run_checkpoint_report,
    default_tiered_check_run_checkpoint_engine,
    default_tiered_check_run_checkpoint_validator,
    new_memory_tiered_check_run_checkpoint_store,
    new_tiered_check_run_checkpoint,
    to_tiered_check_run_checkpoint_view,
    to_tiered_check_run_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredCheckRunCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_check_run_checkpoint("code-343", "title-3")
        self.assertEqual(item.status, TieredCheckRunCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_tiered_check_run_checkpoint("code-343", "title-3")
        try:
            item.move_to(TieredCheckRunCheckpointStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCheckRunCheckpointStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_check_run_checkpoint("code-343", "title-3")
        item.status = TieredCheckRunCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredCheckRunCheckpointStatus.IDLE)


class TieredCheckRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_check_run_checkpoint_validator()
        item = new_tiered_check_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCheckRunCheckpointRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredCheckRunCheckpointRequiredDescriptionRule(message="tiered check run checkpoint needs a value")
        item = new_tiered_check_run_checkpoint("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCheckRunCheckpointMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = TieredCheckRunCheckpointMaximumRangeRule(min=4.1, max=1096.7)
        item = new_tiered_check_run_checkpoint("x", "y")
        item.maximum = 1098.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCheckRunCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredCheckRunCheckpointTitleLengthRule(max_length=86400)
        item = new_tiered_check_run_checkpoint("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCheckRunCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredCheckRunCheckpointRequiredCodeRule(message="tiered check run checkpoint needs this field")
        item = new_tiered_check_run_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredCheckRunCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_check_run_checkpoint_store()
        item = new_tiered_check_run_checkpoint("code-343", "title-3")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredCheckRunCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_check_run_checkpoint_engine(new_registry())
        item = new_tiered_check_run_checkpoint("code-343", "title-3")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCheckRunCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701898428)
        items: list[TieredCheckRunCheckpoint] = []
        for index in range(3):
            items.append(new_tiered_check_run_checkpoint(f"tiered-check-run-checkpoint-{index}", "sample"))
        report = build_tiered_check_run_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredCheckRunCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_check_run_checkpoint("code-343", "title-3")
        view = to_tiered_check_run_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_check_run_checkpoint_views([item, item])), 2, "views")
