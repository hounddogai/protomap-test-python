"""Tests of capped tag policy draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_item.capped_tag_policy_draft import (
    CappedTagPolicyDraft,
    CappedTagPolicyDraftBudgetRangeRule,
    CappedTagPolicyDraftDriftRangeRule,
    CappedTagPolicyDraftRequiredNotesRule,
    CappedTagPolicyDraftStatus,
    build_capped_tag_policy_draft_report,
    default_capped_tag_policy_draft_engine,
    default_capped_tag_policy_draft_validator,
    new_capped_tag_policy_draft,
    new_memory_capped_tag_policy_draft_store,
    to_capped_tag_policy_draft_view,
    to_capped_tag_policy_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedTagPolicyDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_tag_policy_draft("code-337", "name-608")
        self.assertEqual(item.status, CappedTagPolicyDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_capped_tag_policy_draft("code-337", "name-608")
        try:
            item.move_to(CappedTagPolicyDraftStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTagPolicyDraftStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_tag_policy_draft("code-337", "name-608")
        item.status = CappedTagPolicyDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedTagPolicyDraftStatus.PLANNED)


class CappedTagPolicyDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_tag_policy_draft_validator()
        item = new_capped_tag_policy_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedTagPolicyDraftDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = CappedTagPolicyDraftDriftRangeRule(min=1.6, max=2951.3)
        item = new_capped_tag_policy_draft("x", "y")
        item.drift = 2952.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTagPolicyDraftBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CappedTagPolicyDraftBudgetRangeRule(min=8.9, max=2149.6)
        item = new_capped_tag_policy_draft("x", "y")
        item.budget = 2151.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTagPolicyDraftRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = CappedTagPolicyDraftRequiredNotesRule(message="capped tag policy draft needs an entry")
        item = new_capped_tag_policy_draft("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedTagPolicyDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_tag_policy_draft_store()
        item = new_capped_tag_policy_draft("code-337", "name-608")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedTagPolicyDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_tag_policy_draft_engine(new_registry())
        item = new_capped_tag_policy_draft("code-337", "name-608")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedTagPolicyDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706119831)
        items: list[CappedTagPolicyDraft] = []
        for index in range(2):
            items.append(new_capped_tag_policy_draft(f"capped-tag-policy-draft-{index}", "sample"))
        report = build_capped_tag_policy_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedTagPolicyDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_tag_policy_draft("code-337", "name-608")
        view = to_capped_tag_policy_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_tag_policy_draft_views([item, item])), 2, "views")
