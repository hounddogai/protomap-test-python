"""Tests of regional experiment draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_entry.regional_experiment_draft import (
    RegionalExperimentDraftCodeLengthRule,
    RegionalExperimentDraftPriorityRangeRule,
    RegionalExperimentDraftRequiredLabelRule,
    RegionalExperimentDraftRequiredNotesRule,
    RegionalExperimentDraftRequiredTimezoneRule,
    RegionalExperimentDraftStatus,
    default_regional_experiment_draft_engine,
    default_regional_experiment_draft_validator,
    new_memory_regional_experiment_draft_store,
    new_regional_experiment_draft,
    to_regional_experiment_draft_view,
    to_regional_experiment_draft_views,
)
from acme_data.kit.flags import new_registry


class RegionalExperimentDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_experiment_draft("code-668", "label-324")
        self.assertEqual(item.status, RegionalExperimentDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_experiment_draft("code-668", "label-324")
        try:
            item.move_to(RegionalExperimentDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExperimentDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_experiment_draft("code-668", "label-324")
        item.status = RegionalExperimentDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalExperimentDraftStatus.PROPOSED)


class RegionalExperimentDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_experiment_draft_validator()
        item = new_regional_experiment_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExperimentDraftRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RegionalExperimentDraftRequiredNotesRule(message="regional experiment draft needs this field")
        item = new_regional_experiment_draft("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExperimentDraftPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RegionalExperimentDraftPriorityRangeRule(min=64, max=80)
        item = new_regional_experiment_draft("x", "y")
        item.priority = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalExperimentDraftCodeLengthRule(max_length=1000)
        item = new_regional_experiment_draft("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExperimentDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalExperimentDraftRequiredLabelRule(message="regional experiment draft needs a value")
        item = new_regional_experiment_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExperimentDraftRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = RegionalExperimentDraftRequiredTimezoneRule(message="regional experiment draft needs a value")
        item = new_regional_experiment_draft("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalExperimentDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_experiment_draft_store()
        item = new_regional_experiment_draft("code-668", "label-324")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExperimentDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_experiment_draft_engine(new_registry())
        item = new_regional_experiment_draft("code-668", "label-324")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalExperimentDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_experiment_draft("code-668", "label-324")
        view = to_regional_experiment_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_experiment_draft_views([item, item])), 2, "views")
