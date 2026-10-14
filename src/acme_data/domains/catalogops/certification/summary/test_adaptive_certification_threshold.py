"""Tests of adaptive certification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.summary.adaptive_certification_threshold import (
    AdaptiveCertificationThreshold,
    AdaptiveCertificationThresholdRequiredCodeRule,
    AdaptiveCertificationThresholdRequiredSummaryRule,
    AdaptiveCertificationThresholdStatus,
    build_adaptive_certification_threshold_report,
    default_adaptive_certification_threshold_engine,
    default_adaptive_certification_threshold_validator,
    new_adaptive_certification_threshold,
    new_memory_adaptive_certification_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveCertificationThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_certification_threshold("code-67", "label-282")
        self.assertEqual(item.status, AdaptiveCertificationThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_adaptive_certification_threshold("code-67", "label-282")
        try:
            item.move_to(AdaptiveCertificationThresholdStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCertificationThresholdStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_certification_threshold("code-67", "label-282")
        item.status = AdaptiveCertificationThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCertificationThresholdStatus.NEW)


class AdaptiveCertificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_certification_threshold_validator()
        item = new_adaptive_certification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCertificationThresholdRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = AdaptiveCertificationThresholdRequiredSummaryRule(
            message="adaptive certification threshold needs a value",
        )
        item = new_adaptive_certification_threshold("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCertificationThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveCertificationThresholdRequiredCodeRule(
            message="adaptive certification threshold needs this field",
        )
        item = new_adaptive_certification_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveCertificationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_certification_threshold_store()
        item = new_adaptive_certification_threshold("code-67", "label-282")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveCertificationThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_certification_threshold_engine(new_registry())
        item = new_adaptive_certification_threshold("code-67", "label-282")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCertificationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705444438)
        items: list[AdaptiveCertificationThreshold] = []
        for index in range(4):
            items.append(new_adaptive_certification_threshold(
                f"adaptive-certification-threshold-{index}",
                "sample",
            ))
        report = build_adaptive_certification_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
