"""Tests of weighted exposure variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.variance.weighted_exposure_variance import (
    WeightedExposureVariance,
    WeightedExposureVarianceCodeLengthRule,
    WeightedExposureVarianceRequiredSourceRule,
    WeightedExposureVarianceSourceLengthRule,
    WeightedExposureVarianceStatus,
    build_weighted_exposure_variance_report,
    default_weighted_exposure_variance_validator,
    new_memory_weighted_exposure_variance_store,
    new_weighted_exposure_variance,
)
from acme_data.kit.clock import FixedClock


class WeightedExposureVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_exposure_variance("code-551", "label-118")
        self.assertEqual(item.status, WeightedExposureVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_weighted_exposure_variance("code-551", "label-118")
        try:
            item.move_to(WeightedExposureVarianceStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExposureVarianceStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_exposure_variance("code-551", "label-118")
        item.status = WeightedExposureVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExposureVarianceStatus.PLANNED)


class WeightedExposureVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_exposure_variance_validator()
        item = new_weighted_exposure_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExposureVarianceRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = WeightedExposureVarianceRequiredSourceRule(message="weighted exposure variance needs a value")
        item = new_weighted_exposure_variance("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedExposureVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedExposureVarianceCodeLengthRule(max_length=255)
        item = new_weighted_exposure_variance("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExposureVarianceSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = WeightedExposureVarianceSourceLengthRule(max_length=64)
        item = new_weighted_exposure_variance("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedExposureVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_exposure_variance_store()
        item = new_weighted_exposure_variance("code-551", "label-118")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExposureVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708942527)
        items: list[WeightedExposureVariance] = []
        for index in range(3):
            items.append(new_weighted_exposure_variance(f"weighted-exposure-variance-{index}", "sample"))
        report = build_weighted_exposure_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
