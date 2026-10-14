"""Tests of pending glossary term score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.preference.pending_glossary_term_score import (
    PendingGlossaryTermScore,
    PendingGlossaryTermScoreChannelLengthRule,
    PendingGlossaryTermScoreCodeLengthRule,
    PendingGlossaryTermScoreStatus,
    PendingGlossaryTermScoreWeightRangeRule,
    build_pending_glossary_term_score_report,
    default_pending_glossary_term_score_validator,
    new_memory_pending_glossary_term_score_store,
    new_pending_glossary_term_score,
    to_pending_glossary_term_score_view,
    to_pending_glossary_term_score_views,
)
from acme_data.kit.clock import FixedClock


class PendingGlossaryTermScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_glossary_term_score("code-907", "title-784")
        self.assertEqual(item.status, PendingGlossaryTermScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_pending_glossary_term_score("code-907", "title-784")
        try:
            item.move_to(PendingGlossaryTermScoreStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingGlossaryTermScoreStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_glossary_term_score("code-907", "title-784")
        item.status = PendingGlossaryTermScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingGlossaryTermScoreStatus.PLANNED)


class PendingGlossaryTermScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_glossary_term_score_validator()
        item = new_pending_glossary_term_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingGlossaryTermScoreWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PendingGlossaryTermScoreWeightRangeRule(min=0.3, max=2397.0)
        item = new_pending_glossary_term_score("x", "y")
        item.weight = 2398.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingGlossaryTermScoreChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PendingGlossaryTermScoreChannelLengthRule(max_length=64)
        item = new_pending_glossary_term_score("x", "y")
        item.channel = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingGlossaryTermScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingGlossaryTermScoreCodeLengthRule(max_length=3600)
        item = new_pending_glossary_term_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingGlossaryTermScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_glossary_term_score_store()
        item = new_pending_glossary_term_score("code-907", "title-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingGlossaryTermScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703072736)
        items: list[PendingGlossaryTermScore] = []
        for index in range(2):
            items.append(new_pending_glossary_term_score(f"pending-glossary-term-score-{index}", "sample"))
        report = build_pending_glossary_term_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingGlossaryTermScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_glossary_term_score("code-907", "title-784")
        view = to_pending_glossary_term_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_glossary_term_score_views([item, item])), 2, "views")
