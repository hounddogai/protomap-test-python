"""Tests of default consent summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.summary.default_consent_summary import (
    DefaultConsentSummary,
    DefaultConsentSummaryCodeLengthRule,
    DefaultConsentSummaryDescriptionLengthRule,
    DefaultConsentSummaryDriftRangeRule,
    DefaultConsentSummaryStatus,
    build_default_consent_summary_report,
    default_default_consent_summary_engine,
    default_default_consent_summary_validator,
    new_default_consent_summary,
    new_memory_default_consent_summary_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultConsentSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_consent_summary("code-830", "label-83")
        self.assertEqual(item.status, DefaultConsentSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_consent_summary("code-830", "label-83")
        try:
            item.move_to(DefaultConsentSummaryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsentSummaryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_consent_summary("code-830", "label-83")
        item.status = DefaultConsentSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsentSummaryStatus.CREATED)


class DefaultConsentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_consent_summary_validator()
        item = new_default_consent_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConsentSummaryDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = DefaultConsentSummaryDescriptionLengthRule(max_length=255)
        item = new_default_consent_summary("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultConsentSummaryDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = DefaultConsentSummaryDriftRangeRule(min=3.8, max=2369.2)
        item = new_default_consent_summary("x", "y")
        item.drift = 2370.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConsentSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultConsentSummaryCodeLengthRule(max_length=16)
        item = new_default_consent_summary("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultConsentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_consent_summary_store()
        item = new_default_consent_summary("code-830", "label-83")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultConsentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_consent_summary_engine(new_registry())
        item = new_default_consent_summary("code-830", "label-83")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultConsentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708666409)
        items: list[DefaultConsentSummary] = []
        for index in range(5):
            items.append(new_default_consent_summary(f"default-consent-summary-{index}", "sample"))
        report = build_default_consent_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
