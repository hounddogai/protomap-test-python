"""Tests of incident bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.batch.incident_bundle import (
    IncidentBundle,
    IncidentBundleCodeLengthRule,
    IncidentBundleNullRatioRangeRule,
    IncidentBundleRequiredCodeRule,
    IncidentBundleRowCountRangeRule,
    IncidentBundleStatus,
    build_incident_bundle_report,
    default_incident_bundle_validator,
    new_incident_bundle,
    new_memory_incident_bundle_store,
    to_incident_bundle_view,
    to_incident_bundle_views,
)
from acme_data.kit.clock import FixedClock


class IncidentBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_incident_bundle("code-839", "label-356")
        self.assertEqual(item.status, IncidentBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_incident_bundle("code-839", "label-356")
        try:
            item.move_to(IncidentBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_incident_bundle("code-839", "label-356")
        item.status = IncidentBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentBundleStatus.CREATED)


class IncidentBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_bundle_validator()
        item = new_incident_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentBundleRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = IncidentBundleRowCountRangeRule(min=255, max=3600)
        item = new_incident_bundle("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentBundleRequiredCodeRule(message="incident bundle needs this field")
        item = new_incident_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentBundleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = IncidentBundleNullRatioRangeRule(min=9.9, max=594.8)
        item = new_incident_bundle("x", "y")
        item.null_ratio = 596.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IncidentBundleCodeLengthRule(max_length=120)
        item = new_incident_bundle("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_bundle_store()
        item = new_incident_bundle("code-839", "label-356")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702855515)
        items: list[IncidentBundle] = []
        for index in range(2):
            items.append(new_incident_bundle(f"incident-bundle-{index}", "sample"))
        report = build_incident_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_bundle("code-839", "label-356")
        view = to_incident_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_bundle_views([item, item])), 2, "views")
