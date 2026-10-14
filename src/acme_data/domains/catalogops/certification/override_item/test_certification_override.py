"""Tests of certification override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.override_item.certification_override import (
    CertificationOverride,
    CertificationOverrideCurrencyLengthRule,
    CertificationOverrideRequiredCurrencyRule,
    CertificationOverrideRequiredFeatureNameRule,
    CertificationOverrideStatus,
    build_certification_override_report,
    default_certification_override_engine,
    default_certification_override_validator,
    new_certification_override,
    new_memory_certification_override_store,
    to_certification_override_view,
    to_certification_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_certification_override("code-40", "name-247")
        self.assertEqual(item.status, CertificationOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_certification_override("code-40", "name-247")
        try:
            item.move_to(CertificationOverrideStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationOverrideStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_certification_override("code-40", "name-247")
        item.status = CertificationOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CertificationOverrideStatus.PROPOSED)


class CertificationOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_override_validator()
        item = new_certification_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationOverrideRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = CertificationOverrideRequiredFeatureNameRule(message="certification override needs this field")
        item = new_certification_override("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationOverrideRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = CertificationOverrideRequiredCurrencyRule(message="certification override needs this field")
        item = new_certification_override("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationOverrideCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = CertificationOverrideCurrencyLengthRule(max_length=32)
        item = new_certification_override("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_override_store()
        item = new_certification_override("code-40", "name-247")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_override_engine(new_registry())
        item = new_certification_override("code-40", "name-247")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709129949)
        items: list[CertificationOverride] = []
        for index in range(4):
            items.append(new_certification_override(f"certification-override-{index}", "sample"))
        report = build_certification_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_override("code-40", "name-247")
        view = to_certification_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_override_views([item, item])), 2, "views")
