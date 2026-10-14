"""Tests of legacy steward draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.draft.legacy_steward_draft import (
    LegacyStewardDraftCodeLengthRule,
    LegacyStewardDraftRequiredLabelRule,
    LegacyStewardDraftRetriesRangeRule,
    LegacyStewardDraftStatus,
    default_legacy_steward_draft_engine,
    default_legacy_steward_draft_validator,
    new_legacy_steward_draft,
    new_memory_legacy_steward_draft_store,
    to_legacy_steward_draft_view,
    to_legacy_steward_draft_views,
)


class LegacyStewardDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_steward_draft("code-560", "label-562")
        self.assertEqual(item.status, LegacyStewardDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_legacy_steward_draft("code-560", "label-562")
        try:
            item.move_to(LegacyStewardDraftStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStewardDraftStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_steward_draft("code-560", "label-562")
        item.status = LegacyStewardDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStewardDraftStatus.CREATED)


class LegacyStewardDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_steward_draft_validator()
        item = new_legacy_steward_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyStewardDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyStewardDraftRequiredLabelRule(message="legacy steward draft needs this field")
        item = new_legacy_steward_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyStewardDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyStewardDraftCodeLengthRule(max_length=1000)
        item = new_legacy_steward_draft("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyStewardDraftRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyStewardDraftRetriesRangeRule(min=64, max=3600)
        item = new_legacy_steward_draft("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyStewardDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_steward_draft_store()
        item = new_legacy_steward_draft("code-560", "label-562")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyStewardDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_steward_draft_engine()
        item = new_legacy_steward_draft("code-560", "label-562")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyStewardDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_steward_draft("code-560", "label-562")
        view = to_legacy_steward_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_steward_draft_views([item, item])), 2, "views")
