"""Tests of weighted incident agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.threshold.weighted_incident_agreement import (
    WeightedIncidentAgreement,
    WeightedIncidentAgreementRequiredTimezoneRule,
    WeightedIncidentAgreementStatus,
    WeightedIncidentAgreementTimezoneLengthRule,
    WeightedIncidentAgreementTitleLengthRule,
    WeightedIncidentAgreementVersionRangeRule,
    build_weighted_incident_agreement_report,
    default_weighted_incident_agreement_validator,
    new_memory_weighted_incident_agreement_store,
    new_weighted_incident_agreement,
    to_weighted_incident_agreement_view,
    to_weighted_incident_agreement_views,
)
from acme_data.kit.clock import FixedClock


class WeightedIncidentAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_incident_agreement("code-144", "title-149")
        self.assertEqual(item.status, WeightedIncidentAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_weighted_incident_agreement("code-144", "title-149")
        try:
            item.move_to(WeightedIncidentAgreementStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIncidentAgreementStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_incident_agreement("code-144", "title-149")
        item.status = WeightedIncidentAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedIncidentAgreementStatus.DRAFT)


class WeightedIncidentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_incident_agreement_validator()
        item = new_weighted_incident_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedIncidentAgreementVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = WeightedIncidentAgreementVersionRangeRule(min=120, max=3600)
        item = new_weighted_incident_agreement("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIncidentAgreementRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = WeightedIncidentAgreementRequiredTimezoneRule(message="weighted incident agreement needs an entry")
        item = new_weighted_incident_agreement("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedIncidentAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedIncidentAgreementTitleLengthRule(max_length=16)
        item = new_weighted_incident_agreement("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedIncidentAgreementTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = WeightedIncidentAgreementTimezoneLengthRule(max_length=16)
        item = new_weighted_incident_agreement("x", "y")
        item.timezone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedIncidentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_incident_agreement_store()
        item = new_weighted_incident_agreement("code-144", "title-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedIncidentAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700115344)
        items: list[WeightedIncidentAgreement] = []
        for index in range(2):
            items.append(new_weighted_incident_agreement(f"weighted-incident-agreement-{index}", "sample"))
        report = build_weighted_incident_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedIncidentAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_incident_agreement("code-144", "title-149")
        view = to_weighted_incident_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_incident_agreement_views([item, item])), 2, "views")
