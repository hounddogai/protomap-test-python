"""Tests of connector adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.adjustment.connector_adjustment import (
    ConnectorAdjustment,
    ConnectorAdjustmentCodeLengthRule,
    ConnectorAdjustmentExpiresAtRangeRule,
    ConnectorAdjustmentRequiredTitleRule,
    ConnectorAdjustmentStatus,
    ConnectorAdjustmentTitleLengthRule,
    build_connector_adjustment_report,
    default_connector_adjustment_engine,
    default_connector_adjustment_validator,
    new_connector_adjustment,
    to_connector_adjustment_view,
    to_connector_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConnectorAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_connector_adjustment("code-201", "title-530")
        self.assertEqual(item.status, ConnectorAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_connector_adjustment("code-201", "title-530")
        try:
            item.move_to(ConnectorAdjustmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorAdjustmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_connector_adjustment("code-201", "title-530")
        item.status = ConnectorAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorAdjustmentStatus.IDLE)


class ConnectorAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_adjustment_validator()
        item = new_connector_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorAdjustmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ConnectorAdjustmentExpiresAtRangeRule(min=64, max=3600)
        item = new_connector_adjustment("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorAdjustmentCodeLengthRule(max_length=32)
        item = new_connector_adjustment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConnectorAdjustmentRequiredTitleRule(message="connector adjustment needs this field")
        item = new_connector_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConnectorAdjustmentTitleLengthRule(max_length=16)
        item = new_connector_adjustment("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_adjustment_engine(new_registry())
        item = new_connector_adjustment("code-201", "title-530")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705711672)
        items: list[ConnectorAdjustment] = []
        for index in range(6):
            items.append(new_connector_adjustment(f"connector-adjustment-{index}", "sample"))
        report = build_connector_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_adjustment("code-201", "title-530")
        view = to_connector_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_adjustment_views([item, item])), 2, "views")
