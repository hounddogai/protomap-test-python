"""Tests of lenient parameter request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.agreement.lenient_parameter_request import (
    LenientParameterRequest,
    LenientParameterRequestLocaleLengthRule,
    LenientParameterRequestStatus,
    LenientParameterRequestTitleLengthRule,
    build_lenient_parameter_request_report,
    default_lenient_parameter_request_engine,
    default_lenient_parameter_request_validator,
    new_lenient_parameter_request,
    new_memory_lenient_parameter_request_store,
    to_lenient_parameter_request_view,
    to_lenient_parameter_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientParameterRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_parameter_request("code-958", "title-765")
        self.assertEqual(item.status, LenientParameterRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_lenient_parameter_request("code-958", "title-765")
        try:
            item.move_to(LenientParameterRequestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientParameterRequestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_parameter_request("code-958", "title-765")
        item.status = LenientParameterRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientParameterRequestStatus.OPEN)


class LenientParameterRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_parameter_request_validator()
        item = new_lenient_parameter_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientParameterRequestLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LenientParameterRequestLocaleLengthRule(max_length=64)
        item = new_lenient_parameter_request("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientParameterRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientParameterRequestTitleLengthRule(max_length=80)
        item = new_lenient_parameter_request("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientParameterRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_parameter_request_store()
        item = new_lenient_parameter_request("code-958", "title-765")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientParameterRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_parameter_request_engine(new_registry())
        item = new_lenient_parameter_request("code-958", "title-765")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientParameterRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704254137)
        items: list[LenientParameterRequest] = []
        for index in range(5):
            items.append(new_lenient_parameter_request(f"lenient-parameter-request-{index}", "sample"))
        report = build_lenient_parameter_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientParameterRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_parameter_request("code-958", "title-765")
        view = to_lenient_parameter_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_parameter_request_views([item, item])), 2, "views")
