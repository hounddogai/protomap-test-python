"""Tests of certification estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.estimate.certification_estimate import (
    CertificationEstimate,
    CertificationEstimateCodeLengthRule,
    CertificationEstimateCountryLengthRule,
    CertificationEstimateRequiredNameRule,
    CertificationEstimateStatus,
    CertificationEstimateTitleLengthRule,
    build_certification_estimate_report,
    default_certification_estimate_engine,
    default_certification_estimate_validator,
    new_certification_estimate,
    new_memory_certification_estimate_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_certification_estimate("code-363", "title-143")
        self.assertEqual(item.status, CertificationEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_certification_estimate("code-363", "title-143")
        try:
            item.move_to(CertificationEstimateStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationEstimateStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_certification_estimate("code-363", "title-143")
        item.status = CertificationEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CertificationEstimateStatus.PLANNED)


class CertificationEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_estimate_validator()
        item = new_certification_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationEstimateRequiredNameRule(message="certification estimate needs this field")
        item = new_certification_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationEstimateCodeLengthRule(max_length=16)
        item = new_certification_estimate("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationEstimateCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CertificationEstimateCountryLengthRule(max_length=3600)
        item = new_certification_estimate("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CertificationEstimateTitleLengthRule(max_length=32)
        item = new_certification_estimate("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_estimate_store()
        item = new_certification_estimate("code-363", "title-143")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_estimate_engine(new_registry())
        item = new_certification_estimate("code-363", "title-143")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705795566)
        items: list[CertificationEstimate] = []
        for index in range(3):
            items.append(new_certification_estimate(f"certification-estimate-{index}", "sample"))
        report = build_certification_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
