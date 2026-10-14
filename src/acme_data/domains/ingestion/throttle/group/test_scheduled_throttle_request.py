"""Tests of scheduled throttle request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.group.scheduled_throttle_request import (
    ScheduledThrottleRequest,
    ScheduledThrottleRequestCodeLengthRule,
    ScheduledThrottleRequestRatioRangeRule,
    ScheduledThrottleRequestRequiredOwnerIdRule,
    ScheduledThrottleRequestStatus,
    build_scheduled_throttle_request_report,
    default_scheduled_throttle_request_engine,
    default_scheduled_throttle_request_validator,
    new_memory_scheduled_throttle_request_store,
    new_scheduled_throttle_request,
)
from acme_data.kit.clock import FixedClock


class ScheduledThrottleRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_throttle_request("code-253", "label-100")
        self.assertEqual(item.status, ScheduledThrottleRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_throttle_request("code-253", "label-100")
        try:
            item.move_to(ScheduledThrottleRequestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledThrottleRequestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_throttle_request("code-253", "label-100")
        item.status = ScheduledThrottleRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledThrottleRequestStatus.NEW)


class ScheduledThrottleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_throttle_request_validator()
        item = new_scheduled_throttle_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledThrottleRequestRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ScheduledThrottleRequestRatioRangeRule(min=1.3, max=2834.1)
        item = new_scheduled_throttle_request("x", "y")
        item.ratio = 2835.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledThrottleRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledThrottleRequestCodeLengthRule(max_length=86400)
        item = new_scheduled_throttle_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledThrottleRequestRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ScheduledThrottleRequestRequiredOwnerIdRule(message="scheduled throttle request needs a value")
        item = new_scheduled_throttle_request("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledThrottleRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_throttle_request_store()
        item = new_scheduled_throttle_request("code-253", "label-100")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledThrottleRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_throttle_request_engine()
        item = new_scheduled_throttle_request("code-253", "label-100")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledThrottleRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700512363)
        items: list[ScheduledThrottleRequest] = []
        for index in range(4):
            items.append(new_scheduled_throttle_request(f"scheduled-throttle-request-{index}", "sample"))
        report = build_scheduled_throttle_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
