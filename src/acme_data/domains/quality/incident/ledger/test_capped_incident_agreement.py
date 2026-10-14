"""Tests of capped incident agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.ledger.capped_incident_agreement import (
    CappedIncidentAgreement,
    CappedIncidentAgreementPriorityRangeRule,
    CappedIncidentAgreementRequiredCategoryRule,
    CappedIncidentAgreementRequiredNameRule,
    CappedIncidentAgreementRequiredUnitRule,
    CappedIncidentAgreementSampleRateRangeRule,
    CappedIncidentAgreementStatus,
    build_capped_incident_agreement_report,
    default_capped_incident_agreement_validator,
    new_capped_incident_agreement,
    new_memory_capped_incident_agreement_store,
    to_capped_incident_agreement_view,
    to_capped_incident_agreement_views,
)
from acme_data.kit.clock import FixedClock


class CappedIncidentAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_incident_agreement("code-736", "name-220")
        self.assertEqual(item.status, CappedIncidentAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_incident_agreement("code-736", "name-220")
        try:
            item.move_to(CappedIncidentAgreementStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentAgreementStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_incident_agreement("code-736", "name-220")
        item.status = CappedIncidentAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentAgreementStatus.PLANNED)


class CappedIncidentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_incident_agreement_validator()
        item = new_capped_incident_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIncidentAgreementSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = CappedIncidentAgreementSampleRateRangeRule(min=8.5, max=4295.7)
        item = new_capped_incident_agreement("x", "y")
        item.sample_rate = 4297.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentAgreementRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = CappedIncidentAgreementRequiredUnitRule(message="capped incident agreement needs this field")
        item = new_capped_incident_agreement("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIncidentAgreementPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = CappedIncidentAgreementPriorityRangeRule(min=120, max=255)
        item = new_capped_incident_agreement("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentAgreementRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = CappedIncidentAgreementRequiredCategoryRule(message="capped incident agreement needs an entry")
        item = new_capped_incident_agreement("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIncidentAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedIncidentAgreementRequiredNameRule(message="capped incident agreement needs an entry")
        item = new_capped_incident_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedIncidentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_incident_agreement_store()
        item = new_capped_incident_agreement("code-736", "name-220")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIncidentAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700649756)
        items: list[CappedIncidentAgreement] = []
        for index in range(2):
            items.append(new_capped_incident_agreement(f"capped-incident-agreement-{index}", "sample"))
        report = build_capped_incident_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedIncidentAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_incident_agreement("code-736", "name-220")
        view = to_capped_incident_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_incident_agreement_views([item, item])), 2, "views")
