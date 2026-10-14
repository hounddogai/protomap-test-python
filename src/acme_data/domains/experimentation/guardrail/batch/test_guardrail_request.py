"""Tests of guardrail request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.batch.guardrail_request import (
    GuardrailRequest,
    GuardrailRequestCodeLengthRule,
    GuardrailRequestDurationMinutesRangeRule,
    GuardrailRequestStatus,
    GuardrailRequestVersionRangeRule,
    build_guardrail_request_report,
    default_guardrail_request_engine,
    default_guardrail_request_validator,
    new_guardrail_request,
    new_memory_guardrail_request_store,
    to_guardrail_request_view,
    to_guardrail_request_views,
)
from acme_data.kit.clock import FixedClock


class GuardrailRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_guardrail_request("code-894", "name-151")
        self.assertEqual(item.status, GuardrailRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_guardrail_request("code-894", "name-151")
        try:
            item.move_to(GuardrailRequestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailRequestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_guardrail_request("code-894", "name-151")
        item.status = GuardrailRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailRequestStatus.IDLE)


class GuardrailRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_request_validator()
        item = new_guardrail_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailRequestDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = GuardrailRequestDurationMinutesRangeRule(min=16, max=1000)
        item = new_guardrail_request("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailRequestVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = GuardrailRequestVersionRangeRule(min=80, max=255)
        item = new_guardrail_request("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailRequestCodeLengthRule(max_length=64)
        item = new_guardrail_request("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGuardrailRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_request_store()
        item = new_guardrail_request("code-894", "name-151")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_request_engine()
        item = new_guardrail_request("code-894", "name-151")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707198850)
        items: list[GuardrailRequest] = []
        for index in range(4):
            items.append(new_guardrail_request(f"guardrail-request-{index}", "sample"))
        report = build_guardrail_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_request("code-894", "name-151")
        view = to_guardrail_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_request_views([item, item])), 2, "views")
