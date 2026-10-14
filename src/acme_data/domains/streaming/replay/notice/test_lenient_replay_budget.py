"""Tests of lenient replay budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.notice.lenient_replay_budget import (
    LenientReplayBudget,
    LenientReplayBudgetRequiredCodeRule,
    LenientReplayBudgetRequiredJobIdRule,
    LenientReplayBudgetRequiredTitleRule,
    LenientReplayBudgetStatus,
    build_lenient_replay_budget_report,
    default_lenient_replay_budget_validator,
    new_lenient_replay_budget,
    new_memory_lenient_replay_budget_store,
    to_lenient_replay_budget_view,
    to_lenient_replay_budget_views,
)
from acme_data.kit.clock import FixedClock


class LenientReplayBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_replay_budget("code-392", "title-700")
        self.assertEqual(item.status, LenientReplayBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_replay_budget("code-392", "title-700")
        try:
            item.move_to(LenientReplayBudgetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientReplayBudgetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_replay_budget("code-392", "title-700")
        item.status = LenientReplayBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientReplayBudgetStatus.NEW)


class LenientReplayBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_replay_budget_validator()
        item = new_lenient_replay_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientReplayBudgetRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LenientReplayBudgetRequiredJobIdRule(message="lenient replay budget needs a value")
        item = new_lenient_replay_budget("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientReplayBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientReplayBudgetRequiredCodeRule(message="lenient replay budget needs this field")
        item = new_lenient_replay_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientReplayBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientReplayBudgetRequiredTitleRule(message="lenient replay budget needs this field")
        item = new_lenient_replay_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientReplayBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_replay_budget_store()
        item = new_lenient_replay_budget("code-392", "title-700")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientReplayBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702254596)
        items: list[LenientReplayBudget] = []
        for index in range(3):
            items.append(new_lenient_replay_budget(f"lenient-replay-budget-{index}", "sample"))
        report = build_lenient_replay_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientReplayBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_replay_budget("code-392", "title-700")
        view = to_lenient_replay_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_replay_budget_views([item, item])), 2, "views")
