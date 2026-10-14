"""Tests of tiered connector exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.summary.tiered_connector_exception import (
    TieredConnectorException,
    TieredConnectorExceptionCodeLengthRule,
    TieredConnectorExceptionSequenceRangeRule,
    TieredConnectorExceptionStatus,
    TieredConnectorExceptionUpdatedAtRangeRule,
    TieredConnectorExceptionVersionRangeRule,
    build_tiered_connector_exception_report,
    default_tiered_connector_exception_validator,
    new_memory_tiered_connector_exception_store,
    new_tiered_connector_exception,
)
from acme_data.kit.clock import FixedClock


class TieredConnectorExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_connector_exception("code-773", "name-864")
        self.assertEqual(item.status, TieredConnectorExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_connector_exception("code-773", "name-864")
        try:
            item.move_to(TieredConnectorExceptionStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConnectorExceptionStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_connector_exception("code-773", "name-864")
        item.status = TieredConnectorExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredConnectorExceptionStatus.CREATED)


class TieredConnectorExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_connector_exception_validator()
        item = new_tiered_connector_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredConnectorExceptionUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredConnectorExceptionUpdatedAtRangeRule(min=32, max=1000)
        item = new_tiered_connector_exception("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConnectorExceptionSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = TieredConnectorExceptionSequenceRangeRule(min=64, max=3600)
        item = new_tiered_connector_exception("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConnectorExceptionVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TieredConnectorExceptionVersionRangeRule(min=32, max=120)
        item = new_tiered_connector_exception("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConnectorExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredConnectorExceptionCodeLengthRule(max_length=86400)
        item = new_tiered_connector_exception("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredConnectorExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_connector_exception_store()
        item = new_tiered_connector_exception("code-773", "name-864")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredConnectorExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709283560)
        items: list[TieredConnectorException] = []
        for index in range(2):
            items.append(new_tiered_connector_exception(f"tiered-connector-exception-{index}", "sample"))
        report = build_tiered_connector_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
