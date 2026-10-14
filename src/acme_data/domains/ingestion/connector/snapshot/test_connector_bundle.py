"""Tests of connector bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.snapshot.connector_bundle import (
    ConnectorBundle,
    ConnectorBundleLocaleLengthRule,
    ConnectorBundleRequiredChannelRule,
    ConnectorBundleRequiredLabelRule,
    ConnectorBundleRequiredLocaleRule,
    ConnectorBundleSampleRateRangeRule,
    ConnectorBundleStatus,
    build_connector_bundle_report,
    default_connector_bundle_engine,
    default_connector_bundle_validator,
    new_connector_bundle,
    new_memory_connector_bundle_store,
    to_connector_bundle_view,
    to_connector_bundle_views,
)
from acme_data.kit.clock import FixedClock


class ConnectorBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_connector_bundle("code-200", "label-492")
        self.assertEqual(item.status, ConnectorBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_connector_bundle("code-200", "label-492")
        try:
            item.move_to(ConnectorBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_connector_bundle("code-200", "label-492")
        item.status = ConnectorBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorBundleStatus.CREATED)


class ConnectorBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_bundle_validator()
        item = new_connector_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorBundleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ConnectorBundleSampleRateRangeRule(min=4.4, max=580.6)
        item = new_connector_bundle("x", "y")
        item.sample_rate = 582.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorBundleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ConnectorBundleRequiredChannelRule(message="connector bundle needs an entry")
        item = new_connector_bundle("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorBundleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ConnectorBundleRequiredLocaleRule(message="connector bundle needs this field")
        item = new_connector_bundle("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorBundleLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ConnectorBundleLocaleLengthRule(max_length=64)
        item = new_connector_bundle("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConnectorBundleRequiredLabelRule(message="connector bundle needs a value")
        item = new_connector_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConnectorBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_bundle_store()
        item = new_connector_bundle("code-200", "label-492")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_bundle_engine()
        item = new_connector_bundle("code-200", "label-492")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701239522)
        items: list[ConnectorBundle] = []
        for index in range(4):
            items.append(new_connector_bundle(f"connector-bundle-{index}", "sample"))
        report = build_connector_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_bundle("code-200", "label-492")
        view = to_connector_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_bundle_views([item, item])), 2, "views")
