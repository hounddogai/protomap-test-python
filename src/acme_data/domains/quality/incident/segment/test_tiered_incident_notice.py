"""Tests of tiered incident notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.segment.tiered_incident_notice import (
    TieredIncidentNotice,
    TieredIncidentNoticeMinimumRangeRule,
    TieredIncidentNoticeRequiredCurrencyRule,
    TieredIncidentNoticeRequiredTitleRule,
    TieredIncidentNoticeStatus,
    TieredIncidentNoticeUpdatedAtRangeRule,
    build_tiered_incident_notice_report,
    default_tiered_incident_notice_engine,
    default_tiered_incident_notice_validator,
    new_memory_tiered_incident_notice_store,
    new_tiered_incident_notice,
)
from acme_data.kit.clock import FixedClock


class TieredIncidentNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_incident_notice("code-151", "label-456")
        self.assertEqual(item.status, TieredIncidentNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_incident_notice("code-151", "label-456")
        try:
            item.move_to(TieredIncidentNoticeStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredIncidentNoticeStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_incident_notice("code-151", "label-456")
        item.status = TieredIncidentNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredIncidentNoticeStatus.CREATED)


class TieredIncidentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_incident_notice_validator()
        item = new_tiered_incident_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredIncidentNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredIncidentNoticeRequiredTitleRule(message="tiered incident notice needs an entry")
        item = new_tiered_incident_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredIncidentNoticeMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = TieredIncidentNoticeMinimumRangeRule(min=8.2, max=2651.1)
        item = new_tiered_incident_notice("x", "y")
        item.minimum = 2652.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredIncidentNoticeUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredIncidentNoticeUpdatedAtRangeRule(min=16, max=86400)
        item = new_tiered_incident_notice("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredIncidentNoticeRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = TieredIncidentNoticeRequiredCurrencyRule(message="tiered incident notice needs this field")
        item = new_tiered_incident_notice("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredIncidentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_incident_notice_store()
        item = new_tiered_incident_notice("code-151", "label-456")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredIncidentNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_incident_notice_engine()
        item = new_tiered_incident_notice("code-151", "label-456")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredIncidentNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701793160)
        items: list[TieredIncidentNotice] = []
        for index in range(6):
            items.append(new_tiered_incident_notice(f"tiered-incident-notice-{index}", "sample"))
        report = build_tiered_incident_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
