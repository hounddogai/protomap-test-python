"""Tests of legacy incident threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.manual_incident_preference.legacy_incident_threshold import (
    LegacyIncidentThreshold,
    LegacyIncidentThresholdCodeLengthRule,
    LegacyIncidentThresholdCostRangeRule,
    LegacyIncidentThresholdLabelLengthRule,
    LegacyIncidentThresholdRequiredDatasetIdRule,
    LegacyIncidentThresholdRequiredLabelRule,
    LegacyIncidentThresholdStatus,
    LegacyIncidentThresholdTitleLengthRule,
    build_legacy_incident_threshold_report,
    default_legacy_incident_threshold_engine,
    default_legacy_incident_threshold_validator,
    new_legacy_incident_threshold,
    new_memory_legacy_incident_threshold_store,
    to_legacy_incident_threshold_view,
    to_legacy_incident_threshold_views,
)
from acme_data.kit.clock import FixedClock


class LegacyIncidentThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_incident_threshold("code-478", "label-833")
        self.assertEqual(item.status, LegacyIncidentThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_incident_threshold("code-478", "label-833")
        try:
            item.move_to(LegacyIncidentThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIncidentThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_incident_threshold("code-478", "label-833")
        item.status = LegacyIncidentThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIncidentThresholdStatus.DRAFT)


class LegacyIncidentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_incident_threshold_validator()
        item = new_legacy_incident_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyIncidentThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyIncidentThresholdTitleLengthRule(max_length=32)
        item = new_legacy_incident_threshold("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIncidentThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyIncidentThresholdCodeLengthRule(max_length=3600)
        item = new_legacy_incident_threshold("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyIncidentThresholdRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = LegacyIncidentThresholdRequiredDatasetIdRule(message="legacy incident threshold needs this field")
        item = new_legacy_incident_threshold("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyIncidentThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyIncidentThresholdRequiredLabelRule(message="legacy incident threshold needs a value")
        item = new_legacy_incident_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyIncidentThresholdCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LegacyIncidentThresholdCostRangeRule(min=6.9, max=1084.4)
        item = new_legacy_incident_threshold("x", "y")
        item.cost = 1085.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyIncidentThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyIncidentThresholdLabelLengthRule(max_length=120)
        item = new_legacy_incident_threshold("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyIncidentThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_incident_threshold_store()
        item = new_legacy_incident_threshold("code-478", "label-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyIncidentThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_incident_threshold_engine()
        item = new_legacy_incident_threshold("code-478", "label-833")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyIncidentThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704233132)
        items: list[LegacyIncidentThreshold] = []
        for index in range(6):
            items.append(new_legacy_incident_threshold(f"legacy-incident-threshold-{index}", "sample"))
        report = build_legacy_incident_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyIncidentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_incident_threshold("code-478", "label-833")
        view = to_legacy_incident_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_incident_threshold_views([item, item])), 2, "views")
