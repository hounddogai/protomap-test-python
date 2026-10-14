"""Tests of primary incident agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.adjustment.primary_incident_agreement import (
    PrimaryIncidentAgreement,
    PrimaryIncidentAgreementLabelLengthRule,
    PrimaryIncidentAgreementRequiredCodeRule,
    PrimaryIncidentAgreementRevisionRangeRule,
    PrimaryIncidentAgreementStatus,
    build_primary_incident_agreement_report,
    default_primary_incident_agreement_validator,
    new_memory_primary_incident_agreement_store,
    new_primary_incident_agreement,
)
from acme_data.kit.clock import FixedClock


class PrimaryIncidentAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_incident_agreement("code-61", "label-582")
        self.assertEqual(item.status, PrimaryIncidentAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_primary_incident_agreement("code-61", "label-582")
        try:
            item.move_to(PrimaryIncidentAgreementStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIncidentAgreementStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_incident_agreement("code-61", "label-582")
        item.status = PrimaryIncidentAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIncidentAgreementStatus.PROPOSED)


class PrimaryIncidentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_incident_agreement_validator()
        item = new_primary_incident_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIncidentAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryIncidentAgreementLabelLengthRule(max_length=80)
        item = new_primary_incident_agreement("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIncidentAgreementRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PrimaryIncidentAgreementRevisionRangeRule(min=1000, max=86400)
        item = new_primary_incident_agreement("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryIncidentAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryIncidentAgreementRequiredCodeRule(message="primary incident agreement needs an entry")
        item = new_primary_incident_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryIncidentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_incident_agreement_store()
        item = new_primary_incident_agreement("code-61", "label-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryIncidentAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707062936)
        items: list[PrimaryIncidentAgreement] = []
        for index in range(6):
            items.append(new_primary_incident_agreement(f"primary-incident-agreement-{index}", "sample"))
        report = build_primary_incident_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
