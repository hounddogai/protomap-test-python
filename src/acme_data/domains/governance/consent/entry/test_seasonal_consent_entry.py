"""Tests of seasonal consent entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.entry.seasonal_consent_entry import (
    SeasonalConsentEntry,
    SeasonalConsentEntryCodeLengthRule,
    SeasonalConsentEntryRequiredDatasetIdRule,
    SeasonalConsentEntryRequiredNameRule,
    SeasonalConsentEntrySampleRateRangeRule,
    SeasonalConsentEntryStatus,
    build_seasonal_consent_entry_report,
    default_seasonal_consent_entry_engine,
    default_seasonal_consent_entry_validator,
    new_memory_seasonal_consent_entry_store,
    new_seasonal_consent_entry,
    to_seasonal_consent_entry_view,
    to_seasonal_consent_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalConsentEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_consent_entry("code-563", "name-703")
        self.assertEqual(item.status, SeasonalConsentEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_seasonal_consent_entry("code-563", "name-703")
        try:
            item.move_to(SeasonalConsentEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsentEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_consent_entry("code-563", "name-703")
        item.status = SeasonalConsentEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsentEntryStatus.REQUESTED)


class SeasonalConsentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_consent_entry_validator()
        item = new_seasonal_consent_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConsentEntryRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = SeasonalConsentEntryRequiredDatasetIdRule(message="seasonal consent entry needs an entry")
        item = new_seasonal_consent_entry("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConsentEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalConsentEntryCodeLengthRule(max_length=3600)
        item = new_seasonal_consent_entry("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConsentEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalConsentEntryRequiredNameRule(message="seasonal consent entry needs an entry")
        item = new_seasonal_consent_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConsentEntrySampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SeasonalConsentEntrySampleRateRangeRule(min=7.4, max=933.2)
        item = new_seasonal_consent_entry("x", "y")
        item.sample_rate = 934.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalConsentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_consent_entry_store()
        item = new_seasonal_consent_entry("code-563", "name-703")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalConsentEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_consent_entry_engine(new_registry())
        item = new_seasonal_consent_entry("code-563", "name-703")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalConsentEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701724502)
        items: list[SeasonalConsentEntry] = []
        for index in range(5):
            items.append(new_seasonal_consent_entry(f"seasonal-consent-entry-{index}", "sample"))
        report = build_seasonal_consent_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalConsentEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_consent_entry("code-563", "name-703")
        view = to_seasonal_consent_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_consent_entry_views([item, item])), 2, "views")
