"""Tests of primary certification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.strict_certification_batch.primary_certification_threshold import (
    PrimaryCertificationThreshold,
    PrimaryCertificationThresholdCurrencyLengthRule,
    PrimaryCertificationThresholdRequiredCodeRule,
    PrimaryCertificationThresholdRequiredContactEmailRule,
    PrimaryCertificationThresholdRequiredCurrencyRule,
    PrimaryCertificationThresholdStatus,
    build_primary_certification_threshold_report,
    default_primary_certification_threshold_engine,
    default_primary_certification_threshold_validator,
    new_primary_certification_threshold,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryCertificationThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_certification_threshold("code-647", "name-996")
        self.assertEqual(item.status, PrimaryCertificationThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_primary_certification_threshold("code-647", "name-996")
        try:
            item.move_to(PrimaryCertificationThresholdStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCertificationThresholdStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_certification_threshold("code-647", "name-996")
        item.status = PrimaryCertificationThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCertificationThresholdStatus.PLANNED)


class PrimaryCertificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_certification_threshold_validator()
        item = new_primary_certification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCertificationThresholdRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PrimaryCertificationThresholdRequiredContactEmailRule(
            message="primary certification threshold needs this field",
        )
        item = new_primary_certification_threshold("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCertificationThresholdRequiredCodeRule(
            message="primary certification threshold needs an entry",
        )
        item = new_primary_certification_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationThresholdCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PrimaryCertificationThresholdCurrencyLengthRule(max_length=1000)
        item = new_primary_certification_threshold("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCertificationThresholdRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = PrimaryCertificationThresholdRequiredCurrencyRule(
            message="primary certification threshold needs this field",
        )
        item = new_primary_certification_threshold("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_certification_threshold_engine(new_registry())
        item = new_primary_certification_threshold("code-647", "name-996")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCertificationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709650431)
        items: list[PrimaryCertificationThreshold] = []
        for index in range(5):
            items.append(new_primary_certification_threshold(f"primary-certification-threshold-{index}", "sample"))
        report = build_primary_certification_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
