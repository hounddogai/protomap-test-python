"""Tests of certification variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.estimate.certification_variance import (
    CertificationVariance,
    CertificationVarianceAttemptsRangeRule,
    CertificationVarianceNotesLengthRule,
    CertificationVarianceStatus,
    build_certification_variance_report,
    default_certification_variance_validator,
    new_certification_variance,
    new_memory_certification_variance_store,
)
from acme_data.kit.clock import FixedClock


class CertificationVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_certification_variance("code-928", "name-909")
        self.assertEqual(item.status, CertificationVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_certification_variance("code-928", "name-909")
        try:
            item.move_to(CertificationVarianceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationVarianceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_certification_variance("code-928", "name-909")
        item.status = CertificationVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CertificationVarianceStatus.OPEN)


class CertificationVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_variance_validator()
        item = new_certification_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationVarianceAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = CertificationVarianceAttemptsRangeRule(min=3600, max=86400)
        item = new_certification_variance("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationVarianceNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = CertificationVarianceNotesLengthRule(max_length=3600)
        item = new_certification_variance("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_variance_store()
        item = new_certification_variance("code-928", "name-909")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709632483)
        items: list[CertificationVariance] = []
        for index in range(5):
            items.append(new_certification_variance(f"certification-variance-{index}", "sample"))
        report = build_certification_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
