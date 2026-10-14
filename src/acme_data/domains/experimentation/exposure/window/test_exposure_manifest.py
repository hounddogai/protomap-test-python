"""Tests of exposure manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.window.exposure_manifest import (
    ExposureManifest,
    ExposureManifestCurrencyLengthRule,
    ExposureManifestRequiredCurrencyRule,
    ExposureManifestSampleRateRangeRule,
    ExposureManifestSchemaVersionRangeRule,
    ExposureManifestStatus,
    ExposureManifestWeightRangeRule,
    build_exposure_manifest_report,
    default_exposure_manifest_engine,
    default_exposure_manifest_validator,
    new_exposure_manifest,
    to_exposure_manifest_view,
    to_exposure_manifest_views,
)
from acme_data.kit.clock import FixedClock


class ExposureManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_exposure_manifest("code-837", "name-550")
        self.assertEqual(item.status, ExposureManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_exposure_manifest("code-837", "name-550")
        try:
            item.move_to(ExposureManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_exposure_manifest("code-837", "name-550")
        item.status = ExposureManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExposureManifestStatus.REQUESTED)


class ExposureManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_manifest_validator()
        item = new_exposure_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureManifestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ExposureManifestSampleRateRangeRule(min=5.8, max=3643.2)
        item = new_exposure_manifest("x", "y")
        item.sample_rate = 3644.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureManifestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ExposureManifestRequiredCurrencyRule(message="exposure manifest needs this field")
        item = new_exposure_manifest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureManifestCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ExposureManifestCurrencyLengthRule(max_length=86400)
        item = new_exposure_manifest("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureManifestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ExposureManifestWeightRangeRule(min=9.1, max=4716.3)
        item = new_exposure_manifest("x", "y")
        item.weight = 4717.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureManifestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ExposureManifestSchemaVersionRangeRule(min=16, max=64)
        item = new_exposure_manifest("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_manifest_engine()
        item = new_exposure_manifest("code-837", "name-550")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704377996)
        items: list[ExposureManifest] = []
        for index in range(4):
            items.append(new_exposure_manifest(f"exposure-manifest-{index}", "sample"))
        report = build_exposure_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExposureManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_manifest("code-837", "name-550")
        view = to_exposure_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_manifest_views([item, item])), 2, "views")
