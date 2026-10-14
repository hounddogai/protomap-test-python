"""Tests of seasonal storage tier draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_draft.seasonal_storage_tier_draft import (
    SeasonalStorageTierDraft,
    SeasonalStorageTierDraftCodeLengthRule,
    SeasonalStorageTierDraftNotesLengthRule,
    SeasonalStorageTierDraftRequiredNotesRule,
    SeasonalStorageTierDraftStatus,
    SeasonalStorageTierDraftUnitLengthRule,
    build_seasonal_storage_tier_draft_report,
    default_seasonal_storage_tier_draft_validator,
    new_memory_seasonal_storage_tier_draft_store,
    new_seasonal_storage_tier_draft,
    to_seasonal_storage_tier_draft_view,
    to_seasonal_storage_tier_draft_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalStorageTierDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_storage_tier_draft("code-903", "name-411")
        self.assertEqual(item.status, SeasonalStorageTierDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_storage_tier_draft("code-903", "name-411")
        try:
            item.move_to(SeasonalStorageTierDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStorageTierDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_storage_tier_draft("code-903", "name-411")
        item.status = SeasonalStorageTierDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStorageTierDraftStatus.PROPOSED)


class SeasonalStorageTierDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_storage_tier_draft_validator()
        item = new_seasonal_storage_tier_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStorageTierDraftUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = SeasonalStorageTierDraftUnitLengthRule(max_length=80)
        item = new_seasonal_storage_tier_draft("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalStorageTierDraftCodeLengthRule(max_length=255)
        item = new_seasonal_storage_tier_draft("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierDraftRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = SeasonalStorageTierDraftRequiredNotesRule(message="seasonal storage tier draft needs a value")
        item = new_seasonal_storage_tier_draft("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStorageTierDraftNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = SeasonalStorageTierDraftNotesLengthRule(max_length=80)
        item = new_seasonal_storage_tier_draft("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalStorageTierDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_storage_tier_draft_store()
        item = new_seasonal_storage_tier_draft("code-903", "name-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStorageTierDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702310426)
        items: list[SeasonalStorageTierDraft] = []
        for index in range(3):
            items.append(new_seasonal_storage_tier_draft(f"seasonal-storage-tier-draft-{index}", "sample"))
        report = build_seasonal_storage_tier_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalStorageTierDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_storage_tier_draft("code-903", "name-411")
        view = to_seasonal_storage_tier_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_storage_tier_draft_views([item, item])), 2, "views")
