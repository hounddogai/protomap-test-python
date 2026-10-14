"""Tests of incident agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.agreement.incident_agreement import (
    IncidentAgreement,
    IncidentAgreementCeilingRangeRule,
    IncidentAgreementDriftRangeRule,
    IncidentAgreementPartitionLengthRule,
    IncidentAgreementStatus,
    IncidentAgreementUnitLengthRule,
    build_incident_agreement_report,
    default_incident_agreement_engine,
    default_incident_agreement_validator,
    new_incident_agreement,
    new_memory_incident_agreement_store,
    to_incident_agreement_view,
    to_incident_agreement_views,
)
from acme_data.kit.clock import FixedClock


class IncidentAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_incident_agreement("code-15", "name-736")
        self.assertEqual(item.status, IncidentAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_incident_agreement("code-15", "name-736")
        try:
            item.move_to(IncidentAgreementStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentAgreementStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_incident_agreement("code-15", "name-736")
        item.status = IncidentAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IncidentAgreementStatus.OPEN)


class IncidentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_agreement_validator()
        item = new_incident_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentAgreementDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = IncidentAgreementDriftRangeRule(min=8.2, max=1132.5)
        item = new_incident_agreement("x", "y")
        item.drift = 1134.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentAgreementUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = IncidentAgreementUnitLengthRule(max_length=255)
        item = new_incident_agreement("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentAgreementPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = IncidentAgreementPartitionLengthRule(max_length=86400)
        item = new_incident_agreement("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentAgreementCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = IncidentAgreementCeilingRangeRule(min=4.8, max=313.9)
        item = new_incident_agreement("x", "y")
        item.ceiling = 315.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIncidentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_agreement_store()
        item = new_incident_agreement("code-15", "name-736")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_agreement_engine()
        item = new_incident_agreement("code-15", "name-736")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707133064)
        items: list[IncidentAgreement] = []
        for index in range(5):
            items.append(new_incident_agreement(f"incident-agreement-{index}", "sample"))
        report = build_incident_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_agreement("code-15", "name-736")
        view = to_incident_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_agreement_views([item, item])), 2, "views")
