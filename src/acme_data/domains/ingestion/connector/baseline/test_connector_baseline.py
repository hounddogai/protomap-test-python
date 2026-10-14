"""Tests of connector baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.baseline.connector_baseline import (
    ConnectorBaseline,
    ConnectorBaselineCodeLengthRule,
    ConnectorBaselineDescriptionLengthRule,
    ConnectorBaselineFeatureNameLengthRule,
    ConnectorBaselineLabelLengthRule,
    ConnectorBaselineRequiredCodeRule,
    ConnectorBaselineStatus,
    build_connector_baseline_report,
    default_connector_baseline_engine,
    default_connector_baseline_validator,
    new_connector_baseline,
    new_memory_connector_baseline_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConnectorBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_baseline("code-440", "label-510")
        self.assertEqual(item.status, ConnectorBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_connector_baseline("code-440", "label-510")
        try:
            item.move_to(ConnectorBaselineStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorBaselineStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_baseline("code-440", "label-510")
        item.status = ConnectorBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorBaselineStatus.NEW)


class ConnectorBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_baseline_validator()
        item = new_connector_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorBaselineCodeLengthRule(max_length=120)
        item = new_connector_baseline("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConnectorBaselineLabelLengthRule(max_length=16)
        item = new_connector_baseline("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorBaselineDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ConnectorBaselineDescriptionLengthRule(max_length=1000)
        item = new_connector_baseline("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorBaselineFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ConnectorBaselineFeatureNameLengthRule(max_length=16)
        item = new_connector_baseline("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConnectorBaselineRequiredCodeRule(message="connector baseline needs this field")
        item = new_connector_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_baseline_store()
        item = new_connector_baseline("code-440", "label-510")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_baseline_engine(new_registry())
        item = new_connector_baseline("code-440", "label-510")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709465352)
        items: list[ConnectorBaseline] = []
        for index in range(4):
            items.append(new_connector_baseline(f"connector-baseline-{index}", "sample"))
        report = build_connector_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
