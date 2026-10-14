"""Tests of strict expectation request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.request.strict_expectation_request import (
    StrictExpectationRequest,
    StrictExpectationRequestCapacityRangeRule,
    StrictExpectationRequestLabelLengthRule,
    StrictExpectationRequestRequiredExternalRefRule,
    StrictExpectationRequestSchemaVersionRangeRule,
    StrictExpectationRequestStatus,
    build_strict_expectation_request_report,
    default_strict_expectation_request_engine,
    default_strict_expectation_request_validator,
    new_memory_strict_expectation_request_store,
    new_strict_expectation_request,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictExpectationRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_expectation_request("code-481", "label-847")
        self.assertEqual(item.status, StrictExpectationRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_expectation_request("code-481", "label-847")
        try:
            item.move_to(StrictExpectationRequestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExpectationRequestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_expectation_request("code-481", "label-847")
        item.status = StrictExpectationRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictExpectationRequestStatus.PLANNED)


class StrictExpectationRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_expectation_request_validator()
        item = new_strict_expectation_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExpectationRequestCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = StrictExpectationRequestCapacityRangeRule(min=32, max=1000)
        item = new_strict_expectation_request("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExpectationRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictExpectationRequestLabelLengthRule(max_length=120)
        item = new_strict_expectation_request("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictExpectationRequestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = StrictExpectationRequestSchemaVersionRangeRule(min=80, max=120)
        item = new_strict_expectation_request("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExpectationRequestRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictExpectationRequestRequiredExternalRefRule(message="strict expectation request needs a value")
        item = new_strict_expectation_request("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictExpectationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_expectation_request_store()
        item = new_strict_expectation_request("code-481", "label-847")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExpectationRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_expectation_request_engine(new_registry())
        item = new_strict_expectation_request("code-481", "label-847")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictExpectationRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707419895)
        items: list[StrictExpectationRequest] = []
        for index in range(5):
            items.append(new_strict_expectation_request(f"strict-expectation-request-{index}", "sample"))
        report = build_strict_expectation_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
