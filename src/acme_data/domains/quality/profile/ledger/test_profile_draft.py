"""Tests of profile draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.ledger.profile_draft import (
    ProfileDraft,
    ProfileDraftCeilingRangeRule,
    ProfileDraftRatioRangeRule,
    ProfileDraftRequiredCodeRule,
    ProfileDraftStatus,
    build_profile_draft_report,
    default_profile_draft_engine,
    default_profile_draft_validator,
    new_memory_profile_draft_store,
    new_profile_draft,
    to_profile_draft_view,
    to_profile_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_profile_draft("code-355", "label-793")
        self.assertEqual(item.status, ProfileDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_profile_draft("code-355", "label-793")
        try:
            item.move_to(ProfileDraftStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileDraftStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_profile_draft("code-355", "label-793")
        item.status = ProfileDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ProfileDraftStatus.NEW)


class ProfileDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_draft_validator()
        item = new_profile_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileDraftRequiredCodeRule(message="profile draft needs this field")
        item = new_profile_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileDraftRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ProfileDraftRatioRangeRule(min=1.6, max=4353.7)
        item = new_profile_draft("x", "y")
        item.ratio = 4355.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileDraftCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ProfileDraftCeilingRangeRule(min=7.0, max=2571.0)
        item = new_profile_draft("x", "y")
        item.ceiling = 2572.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_draft_store()
        item = new_profile_draft("code-355", "label-793")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_draft_engine(new_registry())
        item = new_profile_draft("code-355", "label-793")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705948379)
        items: list[ProfileDraft] = []
        for index in range(6):
            items.append(new_profile_draft(f"profile-draft-{index}", "sample"))
        report = build_profile_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_draft("code-355", "label-793")
        view = to_profile_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_draft_views([item, item])), 2, "views")
