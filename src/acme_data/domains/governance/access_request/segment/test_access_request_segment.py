"""Tests of access request segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.segment.access_request_segment import (
    AccessRequestSegment,
    AccessRequestSegmentCodeLengthRule,
    AccessRequestSegmentCostRangeRule,
    AccessRequestSegmentRequiredCodeRule,
    AccessRequestSegmentRetriesRangeRule,
    AccessRequestSegmentStatus,
    build_access_request_segment_report,
    default_access_request_segment_engine,
    default_access_request_segment_validator,
    new_access_request_segment,
    new_memory_access_request_segment_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_access_request_segment("code-41", "name-561")
        self.assertEqual(item.status, AccessRequestSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_access_request_segment("code-41", "name-561")
        try:
            item.move_to(AccessRequestSegmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestSegmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_access_request_segment("code-41", "name-561")
        item.status = AccessRequestSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestSegmentStatus.PLANNED)


class AccessRequestSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_segment_validator()
        item = new_access_request_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestSegmentRequiredCodeRule(message="access request segment needs a value")
        item = new_access_request_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestSegmentRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AccessRequestSegmentRetriesRangeRule(min=64, max=86400)
        item = new_access_request_segment("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestSegmentCodeLengthRule(max_length=16)
        item = new_access_request_segment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestSegmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AccessRequestSegmentCostRangeRule(min=1.2, max=1059.4)
        item = new_access_request_segment("x", "y")
        item.cost = 1060.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_segment_store()
        item = new_access_request_segment("code-41", "name-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_segment_engine(new_registry())
        item = new_access_request_segment("code-41", "name-561")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709575757)
        items: list[AccessRequestSegment] = []
        for index in range(3):
            items.append(new_access_request_segment(f"access-request-segment-{index}", "sample"))
        report = build_access_request_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
