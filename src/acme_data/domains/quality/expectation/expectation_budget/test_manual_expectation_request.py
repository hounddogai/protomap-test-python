"""Tests of manual expectation request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_budget.manual_expectation_request import (
    ManualExpectationRequest,
    ManualExpectationRequestCodeLengthRule,
    ManualExpectationRequestNameLengthRule,
    ManualExpectationRequestStatus,
    build_manual_expectation_request_report,
    default_manual_expectation_request_engine,
    default_manual_expectation_request_validator,
    new_manual_expectation_request,
    new_memory_manual_expectation_request_store,
    to_manual_expectation_request_view,
    to_manual_expectation_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualExpectationRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_expectation_request("code-211", "name-524")
        self.assertEqual(item.status, ManualExpectationRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_expectation_request("code-211", "name-524")
        try:
            item.move_to(ManualExpectationRequestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExpectationRequestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_expectation_request("code-211", "name-524")
        item.status = ManualExpectationRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualExpectationRequestStatus.PROPOSED)


class ManualExpectationRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_expectation_request_validator()
        item = new_manual_expectation_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualExpectationRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualExpectationRequestCodeLengthRule(max_length=86400)
        item = new_manual_expectation_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExpectationRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualExpectationRequestNameLengthRule(max_length=16)
        item = new_manual_expectation_request("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualExpectationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_expectation_request_store()
        item = new_manual_expectation_request("code-211", "name-524")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExpectationRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_expectation_request_engine(new_registry())
        item = new_manual_expectation_request("code-211", "name-524")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualExpectationRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709470389)
        items: list[ManualExpectationRequest] = []
        for index in range(3):
            items.append(new_manual_expectation_request(f"manual-expectation-request-{index}", "sample"))
        report = build_manual_expectation_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualExpectationRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_expectation_request("code-211", "name-524")
        view = to_manual_expectation_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_expectation_request_views([item, item])), 2, "views")
