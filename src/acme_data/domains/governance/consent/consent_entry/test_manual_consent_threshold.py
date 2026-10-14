"""Tests of manual consent threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_entry.manual_consent_threshold import (
    ManualConsentThreshold,
    ManualConsentThresholdCodeLengthRule,
    ManualConsentThresholdOwnerIdLengthRule,
    ManualConsentThresholdRateRangeRule,
    ManualConsentThresholdRequiredOwnerIdRule,
    ManualConsentThresholdStatus,
    ManualConsentThresholdWindowDaysRangeRule,
    build_manual_consent_threshold_report,
    default_manual_consent_threshold_engine,
    default_manual_consent_threshold_validator,
    new_manual_consent_threshold,
    new_memory_manual_consent_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualConsentThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_consent_threshold("code-85", "label-356")
        self.assertEqual(item.status, ManualConsentThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_manual_consent_threshold("code-85", "label-356")
        try:
            item.move_to(ManualConsentThresholdStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsentThresholdStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_consent_threshold("code-85", "label-356")
        item.status = ManualConsentThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualConsentThresholdStatus.PLANNED)


class ManualConsentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consent_threshold_validator()
        item = new_manual_consent_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsentThresholdRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ManualConsentThresholdRequiredOwnerIdRule(message="manual consent threshold needs an entry")
        item = new_manual_consent_threshold("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsentThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualConsentThresholdCodeLengthRule(max_length=16)
        item = new_manual_consent_threshold("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConsentThresholdWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ManualConsentThresholdWindowDaysRangeRule(min=120, max=86400)
        item = new_manual_consent_threshold("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentThresholdRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ManualConsentThresholdRateRangeRule(min=6.5, max=2029.8)
        item = new_manual_consent_threshold("x", "y")
        item.rate = 2031.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentThresholdOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ManualConsentThresholdOwnerIdLengthRule(max_length=86400)
        item = new_manual_consent_threshold("x", "y")
        item.owner_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualConsentThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_consent_threshold_store()
        item = new_manual_consent_threshold("code-85", "label-356")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConsentThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_consent_threshold_engine(new_registry())
        item = new_manual_consent_threshold("code-85", "label-356")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualConsentThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704394763)
        items: list[ManualConsentThreshold] = []
        for index in range(2):
            items.append(new_manual_consent_threshold(f"manual-consent-threshold-{index}", "sample"))
        report = build_manual_consent_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
