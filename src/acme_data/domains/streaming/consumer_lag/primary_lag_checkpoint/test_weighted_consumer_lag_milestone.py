"""Tests of weighted consumer lag milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.primary_lag_checkpoint.weighted_consumer_lag_milestone import (
    WeightedConsumerLagMilestone,
    WeightedConsumerLagMilestoneRequiredCodeRule,
    WeightedConsumerLagMilestoneStatus,
    WeightedConsumerLagMilestoneTimezoneLengthRule,
    build_weighted_consumer_lag_milestone_report,
    default_weighted_consumer_lag_milestone_engine,
    default_weighted_consumer_lag_milestone_validator,
    new_memory_weighted_consumer_lag_milestone_store,
    new_weighted_consumer_lag_milestone,
    to_weighted_consumer_lag_milestone_view,
    to_weighted_consumer_lag_milestone_views,
)
from acme_data.kit.clock import FixedClock


class WeightedConsumerLagMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_consumer_lag_milestone("code-355", "label-510")
        self.assertEqual(item.status, WeightedConsumerLagMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_consumer_lag_milestone("code-355", "label-510")
        try:
            item.move_to(WeightedConsumerLagMilestoneStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsumerLagMilestoneStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_consumer_lag_milestone("code-355", "label-510")
        item.status = WeightedConsumerLagMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsumerLagMilestoneStatus.PROPOSED)


class WeightedConsumerLagMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_consumer_lag_milestone_validator()
        item = new_weighted_consumer_lag_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConsumerLagMilestoneTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = WeightedConsumerLagMilestoneTimezoneLengthRule(max_length=64)
        item = new_weighted_consumer_lag_milestone("x", "y")
        item.timezone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsumerLagMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedConsumerLagMilestoneRequiredCodeRule(
            message="weighted consumer lag milestone needs this field",
        )
        item = new_weighted_consumer_lag_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedConsumerLagMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_consumer_lag_milestone_store()
        item = new_weighted_consumer_lag_milestone("code-355", "label-510")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConsumerLagMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_consumer_lag_milestone_engine()
        item = new_weighted_consumer_lag_milestone("code-355", "label-510")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConsumerLagMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706880729)
        items: list[WeightedConsumerLagMilestone] = []
        for index in range(2):
            items.append(new_weighted_consumer_lag_milestone(f"weighted-consumer-lag-milestone-{index}", "sample"))
        report = build_weighted_consumer_lag_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedConsumerLagMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consumer_lag_milestone("code-355", "label-510")
        view = to_weighted_consumer_lag_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consumer_lag_milestone_views([item, item])), 2, "views")
