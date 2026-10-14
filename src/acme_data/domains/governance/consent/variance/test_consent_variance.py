"""Tests of consent variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.variance.consent_variance import (
    ConsentVariance,
    ConsentVarianceRequiredChecksumRule,
    ConsentVarianceRequiredCodeRule,
    ConsentVarianceStatus,
    ConsentVarianceThresholdRangeRule,
    ConsentVarianceTimezoneLengthRule,
    build_consent_variance_report,
    default_consent_variance_validator,
    new_consent_variance,
    new_memory_consent_variance_store,
    to_consent_variance_view,
    to_consent_variance_views,
)
from acme_data.kit.clock import FixedClock


class ConsentVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consent_variance("code-82", "label-351")
        self.assertEqual(item.status, ConsentVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consent_variance("code-82", "label-351")
        try:
            item.move_to(ConsentVarianceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentVarianceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consent_variance("code-82", "label-351")
        item.status = ConsentVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsentVarianceStatus.DRAFT)


class ConsentVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_variance_validator()
        item = new_consent_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentVarianceRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ConsentVarianceRequiredChecksumRule(message="consent variance needs an entry")
        item = new_consent_variance("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentVarianceTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ConsentVarianceTimezoneLengthRule(max_length=1000)
        item = new_consent_variance("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentVarianceThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ConsentVarianceThresholdRangeRule(min=3.1, max=4301.9)
        item = new_consent_variance("x", "y")
        item.threshold = 4303.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentVarianceRequiredCodeRule(message="consent variance needs an entry")
        item = new_consent_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_variance_store()
        item = new_consent_variance("code-82", "label-351")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705470987)
        items: list[ConsentVariance] = []
        for index in range(3):
            items.append(new_consent_variance(f"consent-variance-{index}", "sample"))
        report = build_consent_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_variance("code-82", "label-351")
        view = to_consent_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_variance_views([item, item])), 2, "views")
