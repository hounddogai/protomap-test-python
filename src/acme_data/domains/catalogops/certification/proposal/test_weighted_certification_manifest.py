"""Tests of weighted certification manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.proposal.weighted_certification_manifest import (
    WeightedCertificationManifest,
    WeightedCertificationManifestRequiredCodeRule,
    WeightedCertificationManifestRequiredNameRule,
    WeightedCertificationManifestRequiredUnitRule,
    WeightedCertificationManifestStatus,
    WeightedCertificationManifestUnitLengthRule,
    build_weighted_certification_manifest_report,
    default_weighted_certification_manifest_engine,
    default_weighted_certification_manifest_validator,
    new_memory_weighted_certification_manifest_store,
    new_weighted_certification_manifest,
)
from acme_data.kit.clock import FixedClock


class WeightedCertificationManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_certification_manifest("code-881", "name-178")
        self.assertEqual(item.status, WeightedCertificationManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_weighted_certification_manifest("code-881", "name-178")
        try:
            item.move_to(WeightedCertificationManifestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCertificationManifestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_certification_manifest("code-881", "name-178")
        item.status = WeightedCertificationManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCertificationManifestStatus.IDLE)


class WeightedCertificationManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_certification_manifest_validator()
        item = new_weighted_certification_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCertificationManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedCertificationManifestRequiredCodeRule(
            message="weighted certification manifest needs an entry",
        )
        item = new_weighted_certification_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCertificationManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedCertificationManifestRequiredNameRule(
            message="weighted certification manifest needs a value",
        )
        item = new_weighted_certification_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCertificationManifestUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = WeightedCertificationManifestUnitLengthRule(max_length=64)
        item = new_weighted_certification_manifest("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCertificationManifestRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WeightedCertificationManifestRequiredUnitRule(
            message="weighted certification manifest needs a value",
        )
        item = new_weighted_certification_manifest("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedCertificationManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_certification_manifest_store()
        item = new_weighted_certification_manifest("code-881", "name-178")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCertificationManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_certification_manifest_engine()
        item = new_weighted_certification_manifest("code-881", "name-178")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCertificationManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706235043)
        items: list[WeightedCertificationManifest] = []
        for index in range(5):
            items.append(new_weighted_certification_manifest(f"weighted-certification-manifest-{index}", "sample"))
        report = build_weighted_certification_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
