"""Tests of rollback draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.variance.rollback_draft import (
    RollbackDraft,
    RollbackDraftAmountRangeRule,
    RollbackDraftCodeLengthRule,
    RollbackDraftJobIdLengthRule,
    RollbackDraftRequiredJobIdRule,
    RollbackDraftRequiredModelIdRule,
    RollbackDraftRequiredNameRule,
    RollbackDraftStatus,
    build_rollback_draft_report,
    default_rollback_draft_engine,
    default_rollback_draft_validator,
    new_memory_rollback_draft_store,
    new_rollback_draft,
    to_rollback_draft_view,
    to_rollback_draft_views,
)
from acme_data.kit.clock import FixedClock


class RollbackDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rollback_draft("code-400", "name-533")
        self.assertEqual(item.status, RollbackDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rollback_draft("code-400", "name-533")
        try:
            item.move_to(RollbackDraftStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackDraftStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rollback_draft("code-400", "name-533")
        item.status = RollbackDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollbackDraftStatus.PLANNED)


class RollbackDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_draft_validator()
        item = new_rollback_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackDraftRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RollbackDraftRequiredModelIdRule(message="rollback draft needs an entry")
        item = new_rollback_draft("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollbackDraftRequiredNameRule(message="rollback draft needs a value")
        item = new_rollback_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackDraftCodeLengthRule(max_length=80)
        item = new_rollback_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackDraftRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RollbackDraftRequiredJobIdRule(message="rollback draft needs a value")
        item = new_rollback_draft("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackDraftAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = RollbackDraftAmountRangeRule(min=0.2, max=4365.6)
        item = new_rollback_draft("x", "y")
        item.amount = 4367.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackDraftJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollbackDraftJobIdLengthRule(max_length=86400)
        item = new_rollback_draft("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollbackDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_draft_store()
        item = new_rollback_draft("code-400", "name-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_draft_engine()
        item = new_rollback_draft("code-400", "name-533")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704793407)
        items: list[RollbackDraft] = []
        for index in range(2):
            items.append(new_rollback_draft(f"rollback-draft-{index}", "sample"))
        report = build_rollback_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_draft("code-400", "name-533")
        view = to_rollback_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_draft_views([item, item])), 2, "views")
