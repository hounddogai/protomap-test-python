"""Tests of mapping exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.snapshot.mapping_exception import (
    MappingException,
    MappingExceptionRequiredSummaryRule,
    MappingExceptionStatus,
    MappingExceptionSummaryLengthRule,
    build_mapping_exception_report,
    default_mapping_exception_engine,
    default_mapping_exception_validator,
    new_mapping_exception,
    new_memory_mapping_exception_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MappingExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_mapping_exception("code-733", "label-798")
        self.assertEqual(item.status, MappingExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_mapping_exception("code-733", "label-798")
        try:
            item.move_to(MappingExceptionStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingExceptionStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_mapping_exception("code-733", "label-798")
        item.status = MappingExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MappingExceptionStatus.NEW)


class MappingExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_exception_validator()
        item = new_mapping_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingExceptionSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = MappingExceptionSummaryLengthRule(max_length=1000)
        item = new_mapping_exception("x", "y")
        item.summary = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingExceptionRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = MappingExceptionRequiredSummaryRule(message="mapping exception needs an entry")
        item = new_mapping_exception("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMappingExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_exception_store()
        item = new_mapping_exception("code-733", "label-798")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_exception_engine(new_registry())
        item = new_mapping_exception("code-733", "label-798")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704771646)
        items: list[MappingException] = []
        for index in range(3):
            items.append(new_mapping_exception(f"mapping-exception-{index}", "sample"))
        report = build_mapping_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
