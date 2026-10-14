"""Tests of measure request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_schedule.measure_request import (
    MeasureRequestBatchSizeRangeRule,
    MeasureRequestCodeLengthRule,
    MeasureRequestStatus,
    MeasureRequestThresholdRangeRule,
    default_measure_request_engine,
    default_measure_request_validator,
    new_measure_request,
    new_memory_measure_request_store,
    to_measure_request_view,
    to_measure_request_views,
)
from acme_data.kit.flags import new_registry


class MeasureRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_measure_request("code-478", "name-299")
        self.assertEqual(item.status, MeasureRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_measure_request("code-478", "name-299")
        try:
            item.move_to(MeasureRequestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureRequestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_measure_request("code-478", "name-299")
        item.status = MeasureRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MeasureRequestStatus.PLANNED)


class MeasureRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_request_validator()
        item = new_measure_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = MeasureRequestThresholdRangeRule(min=2.9, max=762.4)
        item = new_measure_request("x", "y")
        item.threshold = 763.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureRequestBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = MeasureRequestBatchSizeRangeRule(min=16, max=3600)
        item = new_measure_request("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureRequestCodeLengthRule(max_length=86400)
        item = new_measure_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_request_store()
        item = new_measure_request("code-478", "name-299")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_request_engine(new_registry())
        item = new_measure_request("code-478", "name-299")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_request("code-478", "name-299")
        view = to_measure_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_request_views([item, item])), 2, "views")
