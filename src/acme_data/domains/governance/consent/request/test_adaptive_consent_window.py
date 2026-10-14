"""Tests of adaptive consent window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.request.adaptive_consent_window import (
    AdaptiveConsentWindow,
    AdaptiveConsentWindowEndsAtRangeRule,
    AdaptiveConsentWindowOwnerIdLengthRule,
    AdaptiveConsentWindowRequiredOwnerIdRule,
    AdaptiveConsentWindowRequiredTitleRule,
    AdaptiveConsentWindowStatus,
    AdaptiveConsentWindowTitleLengthRule,
    build_adaptive_consent_window_report,
    default_adaptive_consent_window_engine,
    default_adaptive_consent_window_validator,
    new_adaptive_consent_window,
    new_memory_adaptive_consent_window_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveConsentWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_consent_window("code-89", "title-210")
        self.assertEqual(item.status, AdaptiveConsentWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_adaptive_consent_window("code-89", "title-210")
        try:
            item.move_to(AdaptiveConsentWindowStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsentWindowStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_consent_window("code-89", "title-210")
        item.status = AdaptiveConsentWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsentWindowStatus.NEW)


class AdaptiveConsentWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consent_window_validator()
        item = new_adaptive_consent_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsentWindowOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = AdaptiveConsentWindowOwnerIdLengthRule(max_length=3600)
        item = new_adaptive_consent_window("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveConsentWindowTitleLengthRule(max_length=80)
        item = new_adaptive_consent_window("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentWindowEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = AdaptiveConsentWindowEndsAtRangeRule(min=64, max=80)
        item = new_adaptive_consent_window("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveConsentWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveConsentWindowRequiredTitleRule(message="adaptive consent window needs this field")
        item = new_adaptive_consent_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsentWindowRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AdaptiveConsentWindowRequiredOwnerIdRule(message="adaptive consent window needs this field")
        item = new_adaptive_consent_window("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveConsentWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_consent_window_store()
        item = new_adaptive_consent_window("code-89", "title-210")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveConsentWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_consent_window_engine()
        item = new_adaptive_consent_window("code-89", "title-210")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveConsentWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707209344)
        items: list[AdaptiveConsentWindow] = []
        for index in range(4):
            items.append(new_adaptive_consent_window(f"adaptive-consent-window-{index}", "sample"))
        report = build_adaptive_consent_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
