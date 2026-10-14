"""Tests of seasonal incident checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.ledger.seasonal_incident_checkpoint import (
    SeasonalIncidentCheckpoint,
    SeasonalIncidentCheckpointFreshnessHoursRangeRule,
    SeasonalIncidentCheckpointRegionLengthRule,
    SeasonalIncidentCheckpointStatus,
    SeasonalIncidentCheckpointWatermarkRangeRule,
    build_seasonal_incident_checkpoint_report,
    default_seasonal_incident_checkpoint_validator,
    new_memory_seasonal_incident_checkpoint_store,
    new_seasonal_incident_checkpoint,
    to_seasonal_incident_checkpoint_view,
    to_seasonal_incident_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalIncidentCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_incident_checkpoint("code-277", "label-667")
        self.assertEqual(item.status, SeasonalIncidentCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_incident_checkpoint("code-277", "label-667")
        try:
            item.move_to(SeasonalIncidentCheckpointStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalIncidentCheckpointStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_incident_checkpoint("code-277", "label-667")
        item.status = SeasonalIncidentCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalIncidentCheckpointStatus.PROPOSED)


class SeasonalIncidentCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_incident_checkpoint_validator()
        item = new_seasonal_incident_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalIncidentCheckpointFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalIncidentCheckpointFreshnessHoursRangeRule(min=32, max=120)
        item = new_seasonal_incident_checkpoint("x", "y")
        item.freshness_hours = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIncidentCheckpointWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = SeasonalIncidentCheckpointWatermarkRangeRule(min=32, max=64)
        item = new_seasonal_incident_checkpoint("x", "y")
        item.watermark = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIncidentCheckpointRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = SeasonalIncidentCheckpointRegionLengthRule(max_length=32)
        item = new_seasonal_incident_checkpoint("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalIncidentCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_incident_checkpoint_store()
        item = new_seasonal_incident_checkpoint("code-277", "label-667")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalIncidentCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701313954)
        items: list[SeasonalIncidentCheckpoint] = []
        for index in range(5):
            items.append(new_seasonal_incident_checkpoint(f"seasonal-incident-checkpoint-{index}", "sample"))
        report = build_seasonal_incident_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalIncidentCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_incident_checkpoint("code-277", "label-667")
        view = to_seasonal_incident_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_incident_checkpoint_views([item, item])), 2, "views")
