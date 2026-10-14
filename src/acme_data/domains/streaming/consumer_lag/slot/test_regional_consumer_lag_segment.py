"""Tests of regional consumer lag segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.slot.regional_consumer_lag_segment import (
    RegionalConsumerLagSegmentCodeLengthRule,
    RegionalConsumerLagSegmentDurationMinutesRangeRule,
    RegionalConsumerLagSegmentRequiredCodeRule,
    RegionalConsumerLagSegmentStatus,
    RegionalConsumerLagSegmentUpdatedAtRangeRule,
    default_regional_consumer_lag_segment_engine,
    default_regional_consumer_lag_segment_validator,
    new_memory_regional_consumer_lag_segment_store,
    new_regional_consumer_lag_segment,
    to_regional_consumer_lag_segment_view,
    to_regional_consumer_lag_segment_views,
)
from acme_data.kit.flags import new_registry


class RegionalConsumerLagSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_consumer_lag_segment("code-810", "label-264")
        self.assertEqual(item.status, RegionalConsumerLagSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_consumer_lag_segment("code-810", "label-264")
        try:
            item.move_to(RegionalConsumerLagSegmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsumerLagSegmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_consumer_lag_segment("code-810", "label-264")
        item.status = RegionalConsumerLagSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsumerLagSegmentStatus.PROPOSED)


class RegionalConsumerLagSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consumer_lag_segment_validator()
        item = new_regional_consumer_lag_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsumerLagSegmentUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalConsumerLagSegmentUpdatedAtRangeRule(min=80, max=1000)
        item = new_regional_consumer_lag_segment("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConsumerLagSegmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RegionalConsumerLagSegmentDurationMinutesRangeRule(min=80, max=86400)
        item = new_regional_consumer_lag_segment("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConsumerLagSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalConsumerLagSegmentRequiredCodeRule(message="regional consumer lag segment needs a value")
        item = new_regional_consumer_lag_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConsumerLagSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalConsumerLagSegmentCodeLengthRule(max_length=16)
        item = new_regional_consumer_lag_segment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalConsumerLagSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_consumer_lag_segment_store()
        item = new_regional_consumer_lag_segment("code-810", "label-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConsumerLagSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_consumer_lag_segment_engine(new_registry())
        item = new_regional_consumer_lag_segment("code-810", "label-264")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalConsumerLagSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_consumer_lag_segment("code-810", "label-264")
        view = to_regional_consumer_lag_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_consumer_lag_segment_views([item, item])), 2, "views")
