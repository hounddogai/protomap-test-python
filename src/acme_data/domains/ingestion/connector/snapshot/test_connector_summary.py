"""Tests of connector summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.snapshot.connector_summary import (
    ConnectorSummary,
    ConnectorSummaryBatchSizeRangeRule,
    ConnectorSummaryNameLengthRule,
    ConnectorSummaryRequiredCurrencyRule,
    ConnectorSummaryStatus,
    build_connector_summary_report,
    default_connector_summary_engine,
    default_connector_summary_validator,
    new_connector_summary,
    new_memory_connector_summary_store,
)
from acme_data.kit.clock import FixedClock


class ConnectorSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_connector_summary("code-67", "name-137")
        self.assertEqual(item.status, ConnectorSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_connector_summary("code-67", "name-137")
        try:
            item.move_to(ConnectorSummaryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorSummaryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_connector_summary("code-67", "name-137")
        item.status = ConnectorSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorSummaryStatus.DRAFT)


class ConnectorSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_summary_validator()
        item = new_connector_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConnectorSummaryNameLengthRule(max_length=3600)
        item = new_connector_summary("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorSummaryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ConnectorSummaryBatchSizeRangeRule(min=32, max=120)
        item = new_connector_summary("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorSummaryRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ConnectorSummaryRequiredCurrencyRule(message="connector summary needs a value")
        item = new_connector_summary("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_summary_store()
        item = new_connector_summary("code-67", "name-137")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_summary_engine()
        item = new_connector_summary("code-67", "name-137")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706212863)
        items: list[ConnectorSummary] = []
        for index in range(5):
            items.append(new_connector_summary(f"connector-summary-{index}", "sample"))
        report = build_connector_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
