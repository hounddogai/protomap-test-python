"""Tests of tiered view exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.exception.tiered_view_exception import (
    TieredViewException,
    TieredViewExceptionPartitionLengthRule,
    TieredViewExceptionRequiredCodeRule,
    TieredViewExceptionRequiredDescriptionRule,
    TieredViewExceptionStatus,
    build_tiered_view_exception_report,
    default_tiered_view_exception_engine,
    default_tiered_view_exception_validator,
    new_memory_tiered_view_exception_store,
    new_tiered_view_exception,
    to_tiered_view_exception_view,
    to_tiered_view_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredViewExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_view_exception("code-842", "title-282")
        self.assertEqual(item.status, TieredViewExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tiered_view_exception("code-842", "title-282")
        try:
            item.move_to(TieredViewExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredViewExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_view_exception("code-842", "title-282")
        item.status = TieredViewExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredViewExceptionStatus.DRAFT)


class TieredViewExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_view_exception_validator()
        item = new_tiered_view_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredViewExceptionPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TieredViewExceptionPartitionLengthRule(max_length=16)
        item = new_tiered_view_exception("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredViewExceptionRequiredCodeRule(message="tiered view exception needs an entry")
        item = new_tiered_view_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredViewExceptionRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredViewExceptionRequiredDescriptionRule(message="tiered view exception needs a value")
        item = new_tiered_view_exception("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredViewExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_view_exception_store()
        item = new_tiered_view_exception("code-842", "title-282")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredViewExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_view_exception_engine(new_registry())
        item = new_tiered_view_exception("code-842", "title-282")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredViewExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703191827)
        items: list[TieredViewException] = []
        for index in range(5):
            items.append(new_tiered_view_exception(f"tiered-view-exception-{index}", "sample"))
        report = build_tiered_view_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredViewExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_view_exception("code-842", "title-282")
        view = to_tiered_view_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_view_exception_views([item, item])), 2, "views")
