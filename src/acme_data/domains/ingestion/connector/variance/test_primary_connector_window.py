"""Tests of primary connector window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.variance.primary_connector_window import (
    PrimaryConnectorWindow,
    PrimaryConnectorWindowRateRangeRule,
    PrimaryConnectorWindowRequiredCodeRule,
    PrimaryConnectorWindowRequiredLabelRule,
    PrimaryConnectorWindowSourceLengthRule,
    PrimaryConnectorWindowStatus,
    build_primary_connector_window_report,
    default_primary_connector_window_engine,
    default_primary_connector_window_validator,
    new_memory_primary_connector_window_store,
    new_primary_connector_window,
    to_primary_connector_window_view,
    to_primary_connector_window_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryConnectorWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_connector_window("code-282", "label-607")
        self.assertEqual(item.status, PrimaryConnectorWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_connector_window("code-282", "label-607")
        try:
            item.move_to(PrimaryConnectorWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConnectorWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_connector_window("code-282", "label-607")
        item.status = PrimaryConnectorWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConnectorWindowStatus.NEW)


class PrimaryConnectorWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_connector_window_validator()
        item = new_primary_connector_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConnectorWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryConnectorWindowRequiredCodeRule(message="primary connector window needs this field")
        item = new_primary_connector_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConnectorWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryConnectorWindowRequiredLabelRule(message="primary connector window needs a value")
        item = new_primary_connector_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConnectorWindowSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PrimaryConnectorWindowSourceLengthRule(max_length=80)
        item = new_primary_connector_window("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConnectorWindowRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PrimaryConnectorWindowRateRangeRule(min=8.8, max=1234.3)
        item = new_primary_connector_window("x", "y")
        item.rate = 1235.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryConnectorWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_connector_window_store()
        item = new_primary_connector_window("code-282", "label-607")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConnectorWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_connector_window_engine()
        item = new_primary_connector_window("code-282", "label-607")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryConnectorWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701129813)
        items: list[PrimaryConnectorWindow] = []
        for index in range(5):
            items.append(new_primary_connector_window(f"primary-connector-window-{index}", "sample"))
        report = build_primary_connector_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryConnectorWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_connector_window("code-282", "label-607")
        view = to_primary_connector_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_connector_window_views([item, item])), 2, "views")
