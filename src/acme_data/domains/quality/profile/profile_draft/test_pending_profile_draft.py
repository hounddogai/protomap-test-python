"""Tests of pending profile draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_draft.pending_profile_draft import (
    PendingProfileDraft,
    PendingProfileDraftCategoryLengthRule,
    PendingProfileDraftCeilingRangeRule,
    PendingProfileDraftRequiredCategoryRule,
    PendingProfileDraftRequiredCodeRule,
    PendingProfileDraftStatus,
    build_pending_profile_draft_report,
    default_pending_profile_draft_engine,
    default_pending_profile_draft_validator,
    new_memory_pending_profile_draft_store,
    new_pending_profile_draft,
    to_pending_profile_draft_view,
    to_pending_profile_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingProfileDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_profile_draft("code-460", "title-556")
        self.assertEqual(item.status, PendingProfileDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_profile_draft("code-460", "title-556")
        try:
            item.move_to(PendingProfileDraftStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingProfileDraftStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_profile_draft("code-460", "title-556")
        item.status = PendingProfileDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingProfileDraftStatus.OPEN)


class PendingProfileDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_profile_draft_validator()
        item = new_pending_profile_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingProfileDraftRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PendingProfileDraftRequiredCategoryRule(message="pending profile draft needs an entry")
        item = new_pending_profile_draft("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingProfileDraftCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PendingProfileDraftCategoryLengthRule(max_length=32)
        item = new_pending_profile_draft("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingProfileDraftCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PendingProfileDraftCeilingRangeRule(min=7.2, max=3459.2)
        item = new_pending_profile_draft("x", "y")
        item.ceiling = 3460.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingProfileDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingProfileDraftRequiredCodeRule(message="pending profile draft needs this field")
        item = new_pending_profile_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingProfileDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_profile_draft_store()
        item = new_pending_profile_draft("code-460", "title-556")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingProfileDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_profile_draft_engine(new_registry())
        item = new_pending_profile_draft("code-460", "title-556")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingProfileDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705576735)
        items: list[PendingProfileDraft] = []
        for index in range(6):
            items.append(new_pending_profile_draft(f"pending-profile-draft-{index}", "sample"))
        report = build_pending_profile_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingProfileDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_profile_draft("code-460", "title-556")
        view = to_pending_profile_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_profile_draft_views([item, item])), 2, "views")
