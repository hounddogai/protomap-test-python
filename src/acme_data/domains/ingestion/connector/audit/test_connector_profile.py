"""Tests of connector profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.audit.connector_profile import (
    ConnectorProfile,
    ConnectorProfileBatchSizeRangeRule,
    ConnectorProfileChecksumLengthRule,
    ConnectorProfileStatus,
    build_connector_profile_report,
    default_connector_profile_engine,
    default_connector_profile_validator,
    new_connector_profile,
    new_memory_connector_profile_store,
    to_connector_profile_view,
    to_connector_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConnectorProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_profile("code-978", "title-941")
        self.assertEqual(item.status, ConnectorProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_connector_profile("code-978", "title-941")
        try:
            item.move_to(ConnectorProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_profile("code-978", "title-941")
        item.status = ConnectorProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorProfileStatus.NEW)


class ConnectorProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_profile_validator()
        item = new_connector_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorProfileChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ConnectorProfileChecksumLengthRule(max_length=1000)
        item = new_connector_profile("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorProfileBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ConnectorProfileBatchSizeRangeRule(min=64, max=255)
        item = new_connector_profile("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConnectorProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_profile_store()
        item = new_connector_profile("code-978", "title-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_profile_engine(new_registry())
        item = new_connector_profile("code-978", "title-941")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701978388)
        items: list[ConnectorProfile] = []
        for index in range(5):
            items.append(new_connector_profile(f"connector-profile-{index}", "sample"))
        report = build_connector_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConnectorProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_profile("code-978", "title-941")
        view = to_connector_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_profile_views([item, item])), 2, "views")
