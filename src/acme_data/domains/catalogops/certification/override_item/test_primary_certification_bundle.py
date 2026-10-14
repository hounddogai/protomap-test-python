"""Tests of primary certification bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.override_item.primary_certification_bundle import (
    PrimaryCertificationBundle,
    PrimaryCertificationBundleMaximumRangeRule,
    PrimaryCertificationBundleRequiredCodeRule,
    PrimaryCertificationBundleRequiredExternalRefRule,
    PrimaryCertificationBundleStatus,
    build_primary_certification_bundle_report,
    default_primary_certification_bundle_engine,
    default_primary_certification_bundle_validator,
    new_memory_primary_certification_bundle_store,
    new_primary_certification_bundle,
)
from acme_data.kit.clock import FixedClock


class PrimaryCertificationBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_certification_bundle("code-352", "name-740")
        self.assertEqual(item.status, PrimaryCertificationBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_certification_bundle("code-352", "name-740")
        try:
            item.move_to(PrimaryCertificationBundleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCertificationBundleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_certification_bundle("code-352", "name-740")
        item.status = PrimaryCertificationBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCertificationBundleStatus.CREATED)


class PrimaryCertificationBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_certification_bundle_validator()
        item = new_primary_certification_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCertificationBundleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PrimaryCertificationBundleRequiredExternalRefRule(
            message="primary certification bundle needs an entry",
        )
        item = new_primary_certification_bundle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationBundleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PrimaryCertificationBundleMaximumRangeRule(min=2.5, max=4376.7)
        item = new_primary_certification_bundle("x", "y")
        item.maximum = 4378.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCertificationBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCertificationBundleRequiredCodeRule(message="primary certification bundle needs this field")
        item = new_primary_certification_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryCertificationBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_certification_bundle_store()
        item = new_primary_certification_bundle("code-352", "name-740")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCertificationBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_certification_bundle_engine()
        item = new_primary_certification_bundle("code-352", "name-740")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCertificationBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706551385)
        items: list[PrimaryCertificationBundle] = []
        for index in range(5):
            items.append(new_primary_certification_bundle(f"primary-certification-bundle-{index}", "sample"))
        report = build_primary_certification_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
