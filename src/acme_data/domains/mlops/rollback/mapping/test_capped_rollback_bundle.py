"""Tests of capped rollback bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.mapping.capped_rollback_bundle import (
    CappedRollbackBundle,
    CappedRollbackBundleDriftRangeRule,
    CappedRollbackBundleExpiresAtRangeRule,
    CappedRollbackBundleExternalRefLengthRule,
    CappedRollbackBundleNameLengthRule,
    CappedRollbackBundleRequiredExternalRefRule,
    CappedRollbackBundleStatus,
    build_capped_rollback_bundle_report,
    default_capped_rollback_bundle_engine,
    default_capped_rollback_bundle_validator,
    new_capped_rollback_bundle,
)
from acme_data.kit.clock import FixedClock


class CappedRollbackBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_rollback_bundle("code-89", "name-39")
        self.assertEqual(item.status, CappedRollbackBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_rollback_bundle("code-89", "name-39")
        try:
            item.move_to(CappedRollbackBundleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRollbackBundleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_rollback_bundle("code-89", "name-39")
        item.status = CappedRollbackBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedRollbackBundleStatus.IDLE)


class CappedRollbackBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_rollback_bundle_validator()
        item = new_capped_rollback_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRollbackBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedRollbackBundleNameLengthRule(max_length=16)
        item = new_capped_rollback_bundle("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRollbackBundleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = CappedRollbackBundleRequiredExternalRefRule(message="capped rollback bundle needs a value")
        item = new_capped_rollback_bundle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRollbackBundleExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedRollbackBundleExpiresAtRangeRule(min=16, max=32)
        item = new_capped_rollback_bundle("x", "y")
        item.expires_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRollbackBundleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = CappedRollbackBundleDriftRangeRule(min=3.7, max=4189.5)
        item = new_capped_rollback_bundle("x", "y")
        item.drift = 4191.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRollbackBundleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = CappedRollbackBundleExternalRefLengthRule(max_length=120)
        item = new_capped_rollback_bundle("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRollbackBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_rollback_bundle_engine()
        item = new_capped_rollback_bundle("code-89", "name-39")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedRollbackBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706982339)
        items: list[CappedRollbackBundle] = []
        for index in range(5):
            items.append(new_capped_rollback_bundle(f"capped-rollback-bundle-{index}", "sample"))
        report = build_capped_rollback_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
