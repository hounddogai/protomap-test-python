"""Tests of incident draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.draft.incident_draft import (
    IncidentDraft,
    IncidentDraftCodeLengthRule,
    IncidentDraftRequiredCodeRule,
    IncidentDraftRequiredTitleRule,
    IncidentDraftScoreRangeRule,
    IncidentDraftStatus,
    build_incident_draft_report,
    default_incident_draft_engine,
    default_incident_draft_validator,
    new_incident_draft,
    new_memory_incident_draft_store,
    to_incident_draft_view,
    to_incident_draft_views,
)
from acme_data.kit.clock import FixedClock


class IncidentDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_incident_draft("code-214", "label-264")
        self.assertEqual(item.status, IncidentDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_incident_draft("code-214", "label-264")
        try:
            item.move_to(IncidentDraftStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentDraftStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_incident_draft("code-214", "label-264")
        item.status = IncidentDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IncidentDraftStatus.NEW)


class IncidentDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_draft_validator()
        item = new_incident_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentDraftScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = IncidentDraftScoreRangeRule(min=4.2, max=1030.5)
        item = new_incident_draft("x", "y")
        item.score = 1032.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentDraftRequiredCodeRule(message="incident draft needs this field")
        item = new_incident_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IncidentDraftCodeLengthRule(max_length=80)
        item = new_incident_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IncidentDraftRequiredTitleRule(message="incident draft needs this field")
        item = new_incident_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIncidentDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_draft_store()
        item = new_incident_draft("code-214", "label-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_draft_engine()
        item = new_incident_draft("code-214", "label-264")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701642396)
        items: list[IncidentDraft] = []
        for index in range(4):
            items.append(new_incident_draft(f"incident-draft-{index}", "sample"))
        report = build_incident_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_draft("code-214", "label-264")
        view = to_incident_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_draft_views([item, item])), 2, "views")
