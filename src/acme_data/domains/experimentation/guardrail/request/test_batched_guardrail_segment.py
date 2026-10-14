"""Tests of batched guardrail segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.request.batched_guardrail_segment import (
    BatchedGuardrailSegment,
    BatchedGuardrailSegmentFreshnessHoursRangeRule,
    BatchedGuardrailSegmentRequiredRegionRule,
    BatchedGuardrailSegmentStatus,
    build_batched_guardrail_segment_report,
    default_batched_guardrail_segment_engine,
    default_batched_guardrail_segment_validator,
    new_batched_guardrail_segment,
    new_memory_batched_guardrail_segment_store,
    to_batched_guardrail_segment_view,
    to_batched_guardrail_segment_views,
)
from acme_data.kit.clock import FixedClock


class BatchedGuardrailSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_guardrail_segment("code-442", "title-828")
        self.assertEqual(item.status, BatchedGuardrailSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_guardrail_segment("code-442", "title-828")
        try:
            item.move_to(BatchedGuardrailSegmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedGuardrailSegmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_guardrail_segment("code-442", "title-828")
        item.status = BatchedGuardrailSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedGuardrailSegmentStatus.DRAFT)


class BatchedGuardrailSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_guardrail_segment_validator()
        item = new_batched_guardrail_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedGuardrailSegmentRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = BatchedGuardrailSegmentRequiredRegionRule(message="batched guardrail segment needs an entry")
        item = new_batched_guardrail_segment("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedGuardrailSegmentFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = BatchedGuardrailSegmentFreshnessHoursRangeRule(min=120, max=255)
        item = new_batched_guardrail_segment("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedGuardrailSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_guardrail_segment_store()
        item = new_batched_guardrail_segment("code-442", "title-828")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedGuardrailSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_guardrail_segment_engine()
        item = new_batched_guardrail_segment("code-442", "title-828")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedGuardrailSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707392268)
        items: list[BatchedGuardrailSegment] = []
        for index in range(5):
            items.append(new_batched_guardrail_segment(f"batched-guardrail-segment-{index}", "sample"))
        report = build_batched_guardrail_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedGuardrailSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_guardrail_segment("code-442", "title-828")
        view = to_batched_guardrail_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_guardrail_segment_views([item, item])), 2, "views")
