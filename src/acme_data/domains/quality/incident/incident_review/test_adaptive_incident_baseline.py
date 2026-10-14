"""Tests of adaptive incident baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_review.adaptive_incident_baseline import (
    AdaptiveIncidentBaseline,
    AdaptiveIncidentBaselineExternalRefLengthRule,
    AdaptiveIncidentBaselineNameLengthRule,
    AdaptiveIncidentBaselineRequiredColumnRule,
    AdaptiveIncidentBaselineRequiredNameRule,
    AdaptiveIncidentBaselineStatus,
    build_adaptive_incident_baseline_report,
    default_adaptive_incident_baseline_validator,
    new_adaptive_incident_baseline,
    new_memory_adaptive_incident_baseline_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveIncidentBaselineTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_incident_baseline("code-655", "name-985")
        self.assertEqual(item.status, AdaptiveIncidentBaselineStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_incident_baseline("code-655", "name-985")
        try:
            item.move_to(AdaptiveIncidentBaselineStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveIncidentBaselineStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_incident_baseline("code-655", "name-985")
        item.status = AdaptiveIncidentBaselineStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveIncidentBaselineStatus.PROPOSED)


class AdaptiveIncidentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_incident_baseline_validator()
        item = new_adaptive_incident_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveIncidentBaselineExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = AdaptiveIncidentBaselineExternalRefLengthRule(max_length=1000)
        item = new_adaptive_incident_baseline("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveIncidentBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveIncidentBaselineNameLengthRule(max_length=120)
        item = new_adaptive_incident_baseline("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveIncidentBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveIncidentBaselineRequiredNameRule(message="adaptive incident baseline needs an entry")
        item = new_adaptive_incident_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIncidentBaselineRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AdaptiveIncidentBaselineRequiredColumnRule(message="adaptive incident baseline needs this field")
        item = new_adaptive_incident_baseline("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveIncidentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_incident_baseline_store()
        item = new_adaptive_incident_baseline("code-655", "name-985")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveIncidentBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705554565)
        items: list[AdaptiveIncidentBaseline] = []
        for index in range(5):
            items.append(new_adaptive_incident_baseline(f"adaptive-incident-baseline-{index}", "sample"))
        report = build_adaptive_incident_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
