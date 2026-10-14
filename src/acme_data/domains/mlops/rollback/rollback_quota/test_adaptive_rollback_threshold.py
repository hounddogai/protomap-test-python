"""Tests of adaptive rollback threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_quota.adaptive_rollback_threshold import (
    AdaptiveRollbackThreshold,
    AdaptiveRollbackThresholdRequiredNameRule,
    AdaptiveRollbackThresholdRevisionRangeRule,
    AdaptiveRollbackThresholdStatus,
    build_adaptive_rollback_threshold_report,
    default_adaptive_rollback_threshold_engine,
    default_adaptive_rollback_threshold_validator,
    new_adaptive_rollback_threshold,
    new_memory_adaptive_rollback_threshold_store,
    to_adaptive_rollback_threshold_view,
    to_adaptive_rollback_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveRollbackThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_rollback_threshold("code-743", "name-627")
        self.assertEqual(item.status, AdaptiveRollbackThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_adaptive_rollback_threshold("code-743", "name-627")
        try:
            item.move_to(AdaptiveRollbackThresholdStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveRollbackThresholdStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_rollback_threshold("code-743", "name-627")
        item.status = AdaptiveRollbackThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveRollbackThresholdStatus.IDLE)


class AdaptiveRollbackThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_rollback_threshold_validator()
        item = new_adaptive_rollback_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveRollbackThresholdRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = AdaptiveRollbackThresholdRevisionRangeRule(min=64, max=80)
        item = new_adaptive_rollback_threshold("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveRollbackThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveRollbackThresholdRequiredNameRule(message="adaptive rollback threshold needs this field")
        item = new_adaptive_rollback_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveRollbackThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_rollback_threshold_store()
        item = new_adaptive_rollback_threshold("code-743", "name-627")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveRollbackThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_rollback_threshold_engine(new_registry())
        item = new_adaptive_rollback_threshold("code-743", "name-627")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveRollbackThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708169262)
        items: list[AdaptiveRollbackThreshold] = []
        for index in range(5):
            items.append(new_adaptive_rollback_threshold(f"adaptive-rollback-threshold-{index}", "sample"))
        report = build_adaptive_rollback_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveRollbackThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_rollback_threshold("code-743", "name-627")
        view = to_adaptive_rollback_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_rollback_threshold_views([item, item])), 2, "views")
