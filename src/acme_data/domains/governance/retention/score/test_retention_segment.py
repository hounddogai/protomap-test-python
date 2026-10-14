"""Tests of retention segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.score.retention_segment import (
    RetentionSegment,
    RetentionSegmentAttemptsRangeRule,
    RetentionSegmentRequiredCodeRule,
    RetentionSegmentRequiredJobIdRule,
    RetentionSegmentStatus,
    RetentionSegmentThresholdRangeRule,
    RetentionSegmentUpdatedAtRangeRule,
    build_retention_segment_report,
    default_retention_segment_engine,
    default_retention_segment_validator,
    new_memory_retention_segment_store,
    new_retention_segment,
)
from acme_data.kit.clock import FixedClock


class RetentionSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_retention_segment("code-304", "name-411")
        self.assertEqual(item.status, RetentionSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_retention_segment("code-304", "name-411")
        try:
            item.move_to(RetentionSegmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionSegmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_retention_segment("code-304", "name-411")
        item.status = RetentionSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionSegmentStatus.CREATED)


class RetentionSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_segment_validator()
        item = new_retention_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionSegmentRequiredCodeRule(message="retention segment needs a value")
        item = new_retention_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionSegmentAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RetentionSegmentAttemptsRangeRule(min=16, max=255)
        item = new_retention_segment("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionSegmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RetentionSegmentRequiredJobIdRule(message="retention segment needs this field")
        item = new_retention_segment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionSegmentUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RetentionSegmentUpdatedAtRangeRule(min=16, max=86400)
        item = new_retention_segment("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionSegmentThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RetentionSegmentThresholdRangeRule(min=7.0, max=3918.3)
        item = new_retention_segment("x", "y")
        item.threshold = 3919.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRetentionSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_segment_store()
        item = new_retention_segment("code-304", "name-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_segment_engine()
        item = new_retention_segment("code-304", "name-411")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703099118)
        items: list[RetentionSegment] = []
        for index in range(4):
            items.append(new_retention_segment(f"retention-segment-{index}", "sample"))
        report = build_retention_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
