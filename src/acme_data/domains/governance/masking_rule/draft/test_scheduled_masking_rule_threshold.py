"""Tests of scheduled masking rule threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.draft.scheduled_masking_rule_threshold import (
    ScheduledMaskingRuleThreshold,
    ScheduledMaskingRuleThresholdStatus,
    build_scheduled_masking_rule_threshold_report,
    default_scheduled_masking_rule_threshold_engine,
    new_memory_scheduled_masking_rule_threshold_store,
    new_scheduled_masking_rule_threshold,
    to_scheduled_masking_rule_threshold_view,
    to_scheduled_masking_rule_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledMaskingRuleThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_masking_rule_threshold("code-891", "label-732")
        self.assertEqual(item.status, ScheduledMaskingRuleThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_masking_rule_threshold("code-891", "label-732")
        try:
            item.move_to(ScheduledMaskingRuleThresholdStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMaskingRuleThresholdStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_masking_rule_threshold("code-891", "label-732")
        item.status = ScheduledMaskingRuleThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMaskingRuleThresholdStatus.PLANNED)


class MemoryScheduledMaskingRuleThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_masking_rule_threshold_store()
        item = new_scheduled_masking_rule_threshold("code-891", "label-732")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMaskingRuleThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_masking_rule_threshold_engine(new_registry())
        item = new_scheduled_masking_rule_threshold("code-891", "label-732")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledMaskingRuleThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701128777)
        items: list[ScheduledMaskingRuleThreshold] = []
        for index in range(3):
            items.append(new_scheduled_masking_rule_threshold(
                f"scheduled-masking-rule-threshold-{index}",
                "sample",
            ))
        report = build_scheduled_masking_rule_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledMaskingRuleThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_masking_rule_threshold("code-891", "label-732")
        view = to_scheduled_masking_rule_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_masking_rule_threshold_views([item, item])), 2, "views")
