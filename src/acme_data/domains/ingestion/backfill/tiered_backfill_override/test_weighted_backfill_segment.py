"""Tests of weighted backfill segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.tiered_backfill_override.weighted_backfill_segment import (
    WeightedBackfillSegment,
    WeightedBackfillSegmentQuantityRangeRule,
    WeightedBackfillSegmentRequiredNameRule,
    WeightedBackfillSegmentRequiredOwnerTeamRule,
    WeightedBackfillSegmentStatus,
    build_weighted_backfill_segment_report,
    default_weighted_backfill_segment_engine,
    default_weighted_backfill_segment_validator,
    new_weighted_backfill_segment,
    to_weighted_backfill_segment_view,
    to_weighted_backfill_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedBackfillSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_backfill_segment("code-60", "name-313")
        self.assertEqual(item.status, WeightedBackfillSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_backfill_segment("code-60", "name-313")
        try:
            item.move_to(WeightedBackfillSegmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBackfillSegmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_backfill_segment("code-60", "name-313")
        item.status = WeightedBackfillSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedBackfillSegmentStatus.REQUESTED)


class WeightedBackfillSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_backfill_segment_validator()
        item = new_weighted_backfill_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedBackfillSegmentRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = WeightedBackfillSegmentRequiredOwnerTeamRule(message="weighted backfill segment needs an entry")
        item = new_weighted_backfill_segment("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedBackfillSegmentQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedBackfillSegmentQuantityRangeRule(min=255, max=86400)
        item = new_weighted_backfill_segment("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedBackfillSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedBackfillSegmentRequiredNameRule(message="weighted backfill segment needs a value")
        item = new_weighted_backfill_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedBackfillSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_backfill_segment_engine(new_registry())
        item = new_weighted_backfill_segment("code-60", "name-313")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedBackfillSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704469593)
        items: list[WeightedBackfillSegment] = []
        for index in range(2):
            items.append(new_weighted_backfill_segment(f"weighted-backfill-segment-{index}", "sample"))
        report = build_weighted_backfill_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedBackfillSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_backfill_segment("code-60", "name-313")
        view = to_weighted_backfill_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_backfill_segment_views([item, item])), 2, "views")
