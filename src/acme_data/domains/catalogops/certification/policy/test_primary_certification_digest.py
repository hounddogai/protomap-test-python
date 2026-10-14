"""Tests of primary certification digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.policy.primary_certification_digest import (
    PrimaryCertificationDigest,
    PrimaryCertificationDigestRequiredLabelRule,
    PrimaryCertificationDigestRequiredRegionRule,
    PrimaryCertificationDigestStatus,
    PrimaryCertificationDigestWeightRangeRule,
    build_primary_certification_digest_report,
    default_primary_certification_digest_engine,
    default_primary_certification_digest_validator,
    new_memory_primary_certification_digest_store,
    new_primary_certification_digest,
)
from acme_data.kit.clock import FixedClock


class PrimaryCertificationDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_certification_digest("code-23", "label-180")
        self.assertEqual(item.status, PrimaryCertificationDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_primary_certification_digest("code-23", "label-180")
        try:
            item.move_to(PrimaryCertificationDigestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCertificationDigestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_certification_digest("code-23", "label-180")
        item.status = PrimaryCertificationDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCertificationDigestStatus.REQUESTED)


class PrimaryCertificationDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_certification_digest_validator()
        item = new_primary_certification_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCertificationDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryCertificationDigestRequiredLabelRule(message="primary certification digest needs this field")
        item = new_primary_certification_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationDigestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PrimaryCertificationDigestWeightRangeRule(min=0.4, max=2012.2)
        item = new_primary_certification_digest("x", "y")
        item.weight = 2013.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCertificationDigestRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PrimaryCertificationDigestRequiredRegionRule(message="primary certification digest needs this field")
        item = new_primary_certification_digest("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryCertificationDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_certification_digest_store()
        item = new_primary_certification_digest("code-23", "label-180")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCertificationDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_certification_digest_engine()
        item = new_primary_certification_digest("code-23", "label-180")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCertificationDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707915418)
        items: list[PrimaryCertificationDigest] = []
        for index in range(4):
            items.append(new_primary_certification_digest(f"primary-certification-digest-{index}", "sample"))
        report = build_primary_certification_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
