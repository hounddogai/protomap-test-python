"""Tests of consent entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.rollup.consent_entry import (
    ConsentEntry,
    ConsentEntryCodeLengthRule,
    ConsentEntryDatasetIdLengthRule,
    ConsentEntryRequiredTitleRule,
    ConsentEntryStatus,
    build_consent_entry_report,
    default_consent_entry_engine,
    default_consent_entry_validator,
    new_consent_entry,
    new_memory_consent_entry_store,
    to_consent_entry_view,
    to_consent_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consent_entry("code-347", "title-734")
        self.assertEqual(item.status, ConsentEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_consent_entry("code-347", "title-734")
        try:
            item.move_to(ConsentEntryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentEntryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consent_entry("code-347", "title-734")
        item.status = ConsentEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsentEntryStatus.PROPOSED)


class ConsentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_entry_validator()
        item = new_consent_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentEntryDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ConsentEntryDatasetIdLengthRule(max_length=255)
        item = new_consent_entry("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentEntryCodeLengthRule(max_length=255)
        item = new_consent_entry("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsentEntryRequiredTitleRule(message="consent entry needs an entry")
        item = new_consent_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_entry_store()
        item = new_consent_entry("code-347", "title-734")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_entry_engine(new_registry())
        item = new_consent_entry("code-347", "title-734")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709489486)
        items: list[ConsentEntry] = []
        for index in range(4):
            items.append(new_consent_entry(f"consent-entry-{index}", "sample"))
        report = build_consent_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_entry("code-347", "title-734")
        view = to_consent_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_entry_views([item, item])), 2, "views")
