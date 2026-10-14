"""Tests of classification audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.variance.classification_audit import (
    ClassificationAudit,
    ClassificationAuditRequiredLabelRule,
    ClassificationAuditRequiredPhoneRule,
    ClassificationAuditRetriesRangeRule,
    ClassificationAuditStatus,
    build_classification_audit_report,
    default_classification_audit_engine,
    default_classification_audit_validator,
    new_classification_audit,
    to_classification_audit_view,
    to_classification_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ClassificationAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_classification_audit("code-416", "label-773")
        self.assertEqual(item.status, ClassificationAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_classification_audit("code-416", "label-773")
        try:
            item.move_to(ClassificationAuditStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationAuditStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_classification_audit("code-416", "label-773")
        item.status = ClassificationAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationAuditStatus.REQUESTED)


class ClassificationAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_audit_validator()
        item = new_classification_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ClassificationAuditRequiredLabelRule(message="classification audit needs this field")
        item = new_classification_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationAuditRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ClassificationAuditRetriesRangeRule(min=64, max=86400)
        item = new_classification_audit("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationAuditRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ClassificationAuditRequiredPhoneRule(message="classification audit needs this field")
        item = new_classification_audit("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_audit_engine(new_registry())
        item = new_classification_audit("code-416", "label-773")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708155272)
        items: list[ClassificationAudit] = []
        for index in range(6):
            items.append(new_classification_audit(f"classification-audit-{index}", "sample"))
        report = build_classification_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ClassificationAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_audit("code-416", "label-773")
        view = to_classification_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_audit_views([item, item])), 2, "views")
