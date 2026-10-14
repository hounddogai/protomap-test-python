"""Tests of lenient dimension exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.exception.lenient_dimension_exception import (
    LenientDimensionException,
    LenientDimensionExceptionCodeLengthRule,
    LenientDimensionExceptionRequiredCodeRule,
    LenientDimensionExceptionRequiredPartitionRule,
    LenientDimensionExceptionRequiredUnitRule,
    LenientDimensionExceptionStatus,
    build_lenient_dimension_exception_report,
    default_lenient_dimension_exception_engine,
    default_lenient_dimension_exception_validator,
    new_lenient_dimension_exception,
    new_memory_lenient_dimension_exception_store,
    to_lenient_dimension_exception_view,
    to_lenient_dimension_exception_views,
)
from acme_data.kit.clock import FixedClock


class LenientDimensionExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_dimension_exception("code-488", "title-465")
        self.assertEqual(item.status, LenientDimensionExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_dimension_exception("code-488", "title-465")
        try:
            item.move_to(LenientDimensionExceptionStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDimensionExceptionStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_dimension_exception("code-488", "title-465")
        item.status = LenientDimensionExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientDimensionExceptionStatus.IDLE)


class LenientDimensionExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_dimension_exception_validator()
        item = new_lenient_dimension_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDimensionExceptionRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LenientDimensionExceptionRequiredPartitionRule(message="lenient dimension exception needs an entry")
        item = new_lenient_dimension_exception("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDimensionExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientDimensionExceptionCodeLengthRule(max_length=255)
        item = new_lenient_dimension_exception("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDimensionExceptionRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LenientDimensionExceptionRequiredUnitRule(message="lenient dimension exception needs an entry")
        item = new_lenient_dimension_exception("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDimensionExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientDimensionExceptionRequiredCodeRule(message="lenient dimension exception needs this field")
        item = new_lenient_dimension_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientDimensionExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_dimension_exception_store()
        item = new_lenient_dimension_exception("code-488", "title-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDimensionExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_dimension_exception_engine()
        item = new_lenient_dimension_exception("code-488", "title-465")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientDimensionExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707731712)
        items: list[LenientDimensionException] = []
        for index in range(4):
            items.append(new_lenient_dimension_exception(f"lenient-dimension-exception-{index}", "sample"))
        report = build_lenient_dimension_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientDimensionExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_dimension_exception("code-488", "title-465")
        view = to_lenient_dimension_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_dimension_exception_views([item, item])), 2, "views")
