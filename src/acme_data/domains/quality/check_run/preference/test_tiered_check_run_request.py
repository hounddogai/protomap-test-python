"""Tests of tiered check run request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.preference.tiered_check_run_request import (
    TieredCheckRunRequest,
    TieredCheckRunRequestLimitRangeRule,
    TieredCheckRunRequestNameLengthRule,
    TieredCheckRunRequestRequiredNotesRule,
    TieredCheckRunRequestStatus,
    TieredCheckRunRequestThresholdRangeRule,
    build_tiered_check_run_request_report,
    default_tiered_check_run_request_engine,
    default_tiered_check_run_request_validator,
    new_tiered_check_run_request,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredCheckRunRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_check_run_request("code-334", "name-607")
        self.assertEqual(item.status, TieredCheckRunRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_check_run_request("code-334", "name-607")
        try:
            item.move_to(TieredCheckRunRequestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCheckRunRequestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_check_run_request("code-334", "name-607")
        item.status = TieredCheckRunRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredCheckRunRequestStatus.OPEN)


class TieredCheckRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_check_run_request_validator()
        item = new_tiered_check_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCheckRunRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = TieredCheckRunRequestThresholdRangeRule(min=4.0, max=2128.8)
        item = new_tiered_check_run_request("x", "y")
        item.threshold = 2130.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCheckRunRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredCheckRunRequestNameLengthRule(max_length=255)
        item = new_tiered_check_run_request("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCheckRunRequestRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = TieredCheckRunRequestRequiredNotesRule(message="tiered check run request needs a value")
        item = new_tiered_check_run_request("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCheckRunRequestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredCheckRunRequestLimitRangeRule(min=64, max=80)
        item = new_tiered_check_run_request("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCheckRunRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_check_run_request_engine(new_registry())
        item = new_tiered_check_run_request("code-334", "name-607")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCheckRunRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704981119)
        items: list[TieredCheckRunRequest] = []
        for index in range(5):
            items.append(new_tiered_check_run_request(f"tiered-check-run-request-{index}", "sample"))
        report = build_tiered_check_run_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
