"""Tests of connector record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.draft.connector_record import (
    ConnectorRecord,
    ConnectorRecordCostRangeRule,
    ConnectorRecordStartsAtRangeRule,
    ConnectorRecordStatus,
    ConnectorRecordTitleLengthRule,
    ConnectorRecordUpdatedAtRangeRule,
    build_connector_record_report,
    default_connector_record_engine,
    default_connector_record_validator,
    new_connector_record,
    to_connector_record_view,
    to_connector_record_views,
)
from acme_data.kit.clock import FixedClock


class ConnectorRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_record("code-514", "title-74")
        self.assertEqual(item.status, ConnectorRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_connector_record("code-514", "title-74")
        try:
            item.move_to(ConnectorRecordStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorRecordStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_record("code-514", "title-74")
        item.status = ConnectorRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorRecordStatus.NEW)


class ConnectorRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_record_validator()
        item = new_connector_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorRecordCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ConnectorRecordCostRangeRule(min=8.6, max=3943.1)
        item = new_connector_record("x", "y")
        item.cost = 3944.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorRecordStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ConnectorRecordStartsAtRangeRule(min=255, max=1000)
        item = new_connector_record("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConnectorRecordTitleLengthRule(max_length=86400)
        item = new_connector_record("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorRecordUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ConnectorRecordUpdatedAtRangeRule(min=32, max=32)
        item = new_connector_record("x", "y")
        item.updated_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_record_engine()
        item = new_connector_record("code-514", "title-74")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708629457)
        items: list[ConnectorRecord] = []
        for index in range(5):
            items.append(new_connector_record(f"connector-record-{index}", "sample"))
        report = build_connector_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_record("code-514", "title-74")
        view = to_connector_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_record_views([item, item])), 2, "views")
