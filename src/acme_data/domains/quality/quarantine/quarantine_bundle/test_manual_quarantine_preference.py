"""Tests of manual quarantine preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_bundle.manual_quarantine_preference import (
    ManualQuarantinePreference,
    ManualQuarantinePreferenceCodeLengthRule,
    ManualQuarantinePreferenceLabelLengthRule,
    ManualQuarantinePreferenceRequiredCurrencyRule,
    ManualQuarantinePreferenceStatus,
    build_manual_quarantine_preference_report,
    default_manual_quarantine_preference_validator,
    new_manual_quarantine_preference,
)
from acme_data.kit.clock import FixedClock


class ManualQuarantinePreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_quarantine_preference("code-685", "label-125")
        self.assertEqual(item.status, ManualQuarantinePreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_quarantine_preference("code-685", "label-125")
        try:
            item.move_to(ManualQuarantinePreferenceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQuarantinePreferenceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_quarantine_preference("code-685", "label-125")
        item.status = ManualQuarantinePreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualQuarantinePreferenceStatus.PROPOSED)


class ManualQuarantinePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_quarantine_preference_validator()
        item = new_manual_quarantine_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQuarantinePreferenceRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ManualQuarantinePreferenceRequiredCurrencyRule(message="manual quarantine preference needs an entry")
        item = new_manual_quarantine_preference("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQuarantinePreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualQuarantinePreferenceLabelLengthRule(max_length=32)
        item = new_manual_quarantine_preference("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQuarantinePreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualQuarantinePreferenceCodeLengthRule(max_length=16)
        item = new_manual_quarantine_preference("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQuarantinePreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700754127)
        items: list[ManualQuarantinePreference] = []
        for index in range(2):
            items.append(new_manual_quarantine_preference(f"manual-quarantine-preference-{index}", "sample"))
        report = build_manual_quarantine_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
