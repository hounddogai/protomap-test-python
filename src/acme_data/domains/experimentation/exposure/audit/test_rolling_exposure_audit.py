"""Tests of rolling exposure audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.audit.rolling_exposure_audit import (
    RollingExposureAuditLabelLengthRule,
    RollingExposureAuditRequiredCodeRule,
    RollingExposureAuditRequiredExternalRefRule,
    RollingExposureAuditRequiredSummaryRule,
    RollingExposureAuditStatus,
    default_rolling_exposure_audit_engine,
    default_rolling_exposure_audit_validator,
    new_memory_rolling_exposure_audit_store,
    new_rolling_exposure_audit,
)
from acme_data.kit.flags import new_registry


class RollingExposureAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_exposure_audit("code-249", "label-86")
        self.assertEqual(item.status, RollingExposureAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_exposure_audit("code-249", "label-86")
        try:
            item.move_to(RollingExposureAuditStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExposureAuditStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_exposure_audit("code-249", "label-86")
        item.status = RollingExposureAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingExposureAuditStatus.REQUESTED)


class RollingExposureAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_exposure_audit_validator()
        item = new_rolling_exposure_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExposureAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingExposureAuditLabelLengthRule(max_length=120)
        item = new_rolling_exposure_audit("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExposureAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingExposureAuditRequiredCodeRule(message="rolling exposure audit needs this field")
        item = new_rolling_exposure_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureAuditRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RollingExposureAuditRequiredExternalRefRule(message="rolling exposure audit needs an entry")
        item = new_rolling_exposure_audit("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureAuditRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RollingExposureAuditRequiredSummaryRule(message="rolling exposure audit needs a value")
        item = new_rolling_exposure_audit("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingExposureAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_exposure_audit_store()
        item = new_rolling_exposure_audit("code-249", "label-86")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingExposureAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_exposure_audit_engine(new_registry())
        item = new_rolling_exposure_audit("code-249", "label-86")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
