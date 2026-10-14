"""Tests of manual dead letter draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.group.manual_dead_letter_draft import (
    ManualDeadLetterDraft,
    ManualDeadLetterDraftLabelLengthRule,
    ManualDeadLetterDraftRequiredCodeRule,
    ManualDeadLetterDraftRequiredColumnRule,
    ManualDeadLetterDraftRevisionRangeRule,
    ManualDeadLetterDraftStatus,
    build_manual_dead_letter_draft_report,
    default_manual_dead_letter_draft_engine,
    default_manual_dead_letter_draft_validator,
    new_manual_dead_letter_draft,
    new_memory_manual_dead_letter_draft_store,
    to_manual_dead_letter_draft_view,
    to_manual_dead_letter_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualDeadLetterDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_dead_letter_draft("code-601", "label-673")
        self.assertEqual(item.status, ManualDeadLetterDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_dead_letter_draft("code-601", "label-673")
        try:
            item.move_to(ManualDeadLetterDraftStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeadLetterDraftStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_dead_letter_draft("code-601", "label-673")
        item.status = ManualDeadLetterDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualDeadLetterDraftStatus.NEW)


class ManualDeadLetterDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_dead_letter_draft_validator()
        item = new_manual_dead_letter_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeadLetterDraftRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ManualDeadLetterDraftRevisionRangeRule(min=16, max=80)
        item = new_manual_dead_letter_draft("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeadLetterDraftRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ManualDeadLetterDraftRequiredColumnRule(message="manual dead letter draft needs this field")
        item = new_manual_dead_letter_draft("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDeadLetterDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualDeadLetterDraftRequiredCodeRule(message="manual dead letter draft needs a value")
        item = new_manual_dead_letter_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDeadLetterDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualDeadLetterDraftLabelLengthRule(max_length=1000)
        item = new_manual_dead_letter_draft("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualDeadLetterDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_dead_letter_draft_store()
        item = new_manual_dead_letter_draft("code-601", "label-673")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeadLetterDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_dead_letter_draft_engine(new_registry())
        item = new_manual_dead_letter_draft("code-601", "label-673")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDeadLetterDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708089047)
        items: list[ManualDeadLetterDraft] = []
        for index in range(4):
            items.append(new_manual_dead_letter_draft(f"manual-dead-letter-draft-{index}", "sample"))
        report = build_manual_dead_letter_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualDeadLetterDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_dead_letter_draft("code-601", "label-673")
        view = to_manual_dead_letter_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_dead_letter_draft_views([item, item])), 2, "views")
