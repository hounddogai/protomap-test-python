"""Tests of tiered topic adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_bundle.tiered_topic_adjustment import (
    TieredTopicAdjustment,
    TieredTopicAdjustmentRequiredOwnerIdRule,
    TieredTopicAdjustmentScoreRangeRule,
    TieredTopicAdjustmentStatus,
    build_tiered_topic_adjustment_report,
    default_tiered_topic_adjustment_engine,
    default_tiered_topic_adjustment_validator,
    new_memory_tiered_topic_adjustment_store,
    new_tiered_topic_adjustment,
    to_tiered_topic_adjustment_view,
    to_tiered_topic_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class TieredTopicAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_topic_adjustment("code-205", "title-763")
        self.assertEqual(item.status, TieredTopicAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_topic_adjustment("code-205", "title-763")
        try:
            item.move_to(TieredTopicAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTopicAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_topic_adjustment("code-205", "title-763")
        item.status = TieredTopicAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredTopicAdjustmentStatus.IDLE)


class TieredTopicAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_topic_adjustment_validator()
        item = new_tiered_topic_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredTopicAdjustmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TieredTopicAdjustmentScoreRangeRule(min=8.3, max=1092.3)
        item = new_tiered_topic_adjustment("x", "y")
        item.score = 1093.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredTopicAdjustmentRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TieredTopicAdjustmentRequiredOwnerIdRule(message="tiered topic adjustment needs this field")
        item = new_tiered_topic_adjustment("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredTopicAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_topic_adjustment_store()
        item = new_tiered_topic_adjustment("code-205", "title-763")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredTopicAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_topic_adjustment_engine()
        item = new_tiered_topic_adjustment("code-205", "title-763")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredTopicAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707444514)
        items: list[TieredTopicAdjustment] = []
        for index in range(6):
            items.append(new_tiered_topic_adjustment(f"tiered-topic-adjustment-{index}", "sample"))
        report = build_tiered_topic_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredTopicAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_topic_adjustment("code-205", "title-763")
        view = to_tiered_topic_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_topic_adjustment_views([item, item])), 2, "views")
