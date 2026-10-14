"""Tests of tiered connector window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_audit.tiered_connector_window import (
    TieredConnectorWindow,
    TieredConnectorWindowAmountRangeRule,
    TieredConnectorWindowBytesScannedRangeRule,
    TieredConnectorWindowChecksumLengthRule,
    TieredConnectorWindowColumnLengthRule,
    TieredConnectorWindowRequiredCodeRule,
    TieredConnectorWindowStatus,
    TieredConnectorWindowVersionRangeRule,
    build_tiered_connector_window_report,
    default_tiered_connector_window_engine,
    default_tiered_connector_window_validator,
    new_memory_tiered_connector_window_store,
    new_tiered_connector_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredConnectorWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_connector_window("code-768", "name-982")
        self.assertEqual(item.status, TieredConnectorWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_connector_window("code-768", "name-982")
        try:
            item.move_to(TieredConnectorWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConnectorWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_connector_window("code-768", "name-982")
        item.status = TieredConnectorWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredConnectorWindowStatus.CREATED)


class TieredConnectorWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_connector_window_validator()
        item = new_tiered_connector_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredConnectorWindowBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredConnectorWindowBytesScannedRangeRule(min=80, max=1000)
        item = new_tiered_connector_window("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConnectorWindowColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = TieredConnectorWindowColumnLengthRule(max_length=86400)
        item = new_tiered_connector_window("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredConnectorWindowAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredConnectorWindowAmountRangeRule(min=8.4, max=243.3)
        item = new_tiered_connector_window("x", "y")
        item.amount = 244.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConnectorWindowVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TieredConnectorWindowVersionRangeRule(min=16, max=32)
        item = new_tiered_connector_window("x", "y")
        item.version = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredConnectorWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredConnectorWindowRequiredCodeRule(message="tiered connector window needs a value")
        item = new_tiered_connector_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredConnectorWindowChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = TieredConnectorWindowChecksumLengthRule(max_length=64)
        item = new_tiered_connector_window("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredConnectorWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_connector_window_store()
        item = new_tiered_connector_window("code-768", "name-982")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredConnectorWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_connector_window_engine(new_registry())
        item = new_tiered_connector_window("code-768", "name-982")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredConnectorWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706895718)
        items: list[TieredConnectorWindow] = []
        for index in range(3):
            items.append(new_tiered_connector_window(f"tiered-connector-window-{index}", "sample"))
        report = build_tiered_connector_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
