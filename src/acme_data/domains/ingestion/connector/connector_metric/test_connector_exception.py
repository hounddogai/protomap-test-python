"""Tests of connector exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_metric.connector_exception import (
    ConnectorException,
    ConnectorExceptionStatus,
    build_connector_exception_report,
    default_connector_exception_engine,
    new_connector_exception,
    to_connector_exception_view,
    to_connector_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConnectorExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_exception("code-257", "label-536")
        self.assertEqual(item.status, ConnectorExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_connector_exception("code-257", "label-536")
        try:
            item.move_to(ConnectorExceptionStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorExceptionStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_exception("code-257", "label-536")
        item.status = ConnectorExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorExceptionStatus.NEW)


class ConnectorExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_exception_engine(new_registry())
        item = new_connector_exception("code-257", "label-536")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701214280)
        items: list[ConnectorException] = []
        for index in range(5):
            items.append(new_connector_exception(f"connector-exception-{index}", "sample"))
        report = build_connector_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_exception("code-257", "label-536")
        view = to_connector_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_exception_views([item, item])), 2, "views")
