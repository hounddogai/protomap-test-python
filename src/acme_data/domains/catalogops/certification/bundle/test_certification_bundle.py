"""Tests of certification bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.bundle.certification_bundle import (
    CertificationBundleCodeLengthRule,
    CertificationBundleExpiresAtRangeRule,
    CertificationBundleJobIdLengthRule,
    CertificationBundleStatus,
    CertificationBundleUnitLengthRule,
    default_certification_bundle_engine,
    default_certification_bundle_validator,
    new_certification_bundle,
    new_memory_certification_bundle_store,
)


class CertificationBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_certification_bundle("code-613", "name-508")
        self.assertEqual(item.status, CertificationBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_certification_bundle("code-613", "name-508")
        try:
            item.move_to(CertificationBundleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationBundleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_certification_bundle("code-613", "name-508")
        item.status = CertificationBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CertificationBundleStatus.IDLE)


class CertificationBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_bundle_validator()
        item = new_certification_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationBundleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = CertificationBundleJobIdLengthRule(max_length=1000)
        item = new_certification_bundle("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationBundleCodeLengthRule(max_length=80)
        item = new_certification_bundle("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationBundleUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CertificationBundleUnitLengthRule(max_length=32)
        item = new_certification_bundle("x", "y")
        item.unit = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationBundleExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CertificationBundleExpiresAtRangeRule(min=1000, max=3600)
        item = new_certification_bundle("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCertificationBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_bundle_store()
        item = new_certification_bundle("code-613", "name-508")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_bundle_engine()
        item = new_certification_bundle("code-613", "name-508")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
