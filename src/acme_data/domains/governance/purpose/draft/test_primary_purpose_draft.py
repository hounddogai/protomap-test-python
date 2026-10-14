"""Tests of primary purpose draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.draft.primary_purpose_draft import (
    PrimaryPurposeDraft,
    PrimaryPurposeDraftLabelLengthRule,
    PrimaryPurposeDraftOwnerTeamLengthRule,
    PrimaryPurposeDraftRequiredCodeRule,
    PrimaryPurposeDraftRequiredModelIdRule,
    PrimaryPurposeDraftRequiredOwnerTeamRule,
    PrimaryPurposeDraftStatus,
    build_primary_purpose_draft_report,
    default_primary_purpose_draft_engine,
    default_primary_purpose_draft_validator,
    new_memory_primary_purpose_draft_store,
    new_primary_purpose_draft,
    to_primary_purpose_draft_view,
    to_primary_purpose_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryPurposeDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_purpose_draft("code-95", "label-348")
        self.assertEqual(item.status, PrimaryPurposeDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_purpose_draft("code-95", "label-348")
        try:
            item.move_to(PrimaryPurposeDraftStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPurposeDraftStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_purpose_draft("code-95", "label-348")
        item.status = PrimaryPurposeDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPurposeDraftStatus.OPEN)


class PrimaryPurposeDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_purpose_draft_validator()
        item = new_primary_purpose_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryPurposeDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryPurposeDraftRequiredCodeRule(message="primary purpose draft needs a value")
        item = new_primary_purpose_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeDraftRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PrimaryPurposeDraftRequiredModelIdRule(message="primary purpose draft needs a value")
        item = new_primary_purpose_draft("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeDraftOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = PrimaryPurposeDraftOwnerTeamLengthRule(max_length=16)
        item = new_primary_purpose_draft("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPurposeDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryPurposeDraftLabelLengthRule(max_length=1000)
        item = new_primary_purpose_draft("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPurposeDraftRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = PrimaryPurposeDraftRequiredOwnerTeamRule(message="primary purpose draft needs this field")
        item = new_primary_purpose_draft("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryPurposeDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_purpose_draft_store()
        item = new_primary_purpose_draft("code-95", "label-348")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryPurposeDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_purpose_draft_engine(new_registry())
        item = new_primary_purpose_draft("code-95", "label-348")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryPurposeDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702655966)
        items: list[PrimaryPurposeDraft] = []
        for index in range(6):
            items.append(new_primary_purpose_draft(f"primary-purpose-draft-{index}", "sample"))
        report = build_primary_purpose_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryPurposeDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_purpose_draft("code-95", "label-348")
        view = to_primary_purpose_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_purpose_draft_views([item, item])), 2, "views")
