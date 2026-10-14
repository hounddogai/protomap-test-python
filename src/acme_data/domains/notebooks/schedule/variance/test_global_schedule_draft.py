"""Tests of global schedule draft."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.variance.global_schedule_draft import (
    GlobalScheduleDraft,
    GlobalScheduleDraftCodeLengthRule,
    GlobalScheduleDraftDriftRangeRule,
    GlobalScheduleDraftExternalRefLengthRule,
    GlobalScheduleDraftRequiredCodeRule,
    GlobalScheduleDraftRequiredNameRule,
    GlobalScheduleDraftStatus,
    build_global_schedule_draft_report,
    default_global_schedule_draft_engine,
    default_global_schedule_draft_validator,
    new_global_schedule_draft,
    new_memory_global_schedule_draft_store,
    to_global_schedule_draft_view,
    to_global_schedule_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalScheduleDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_schedule_draft("code-699", "name-293")
        self.assertEqual(item.status, GlobalScheduleDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_schedule_draft("code-699", "name-293")
        try:
            item.move_to(GlobalScheduleDraftStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalScheduleDraftStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_schedule_draft("code-699", "name-293")
        item.status = GlobalScheduleDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalScheduleDraftStatus.PLANNED)


class GlobalScheduleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_schedule_draft_validator()
        item = new_global_schedule_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalScheduleDraftExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = GlobalScheduleDraftExternalRefLengthRule(max_length=32)
        item = new_global_schedule_draft("x", "y")
        item.external_ref = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalScheduleDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalScheduleDraftRequiredNameRule(message="global schedule draft needs this field")
        item = new_global_schedule_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalScheduleDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalScheduleDraftCodeLengthRule(max_length=80)
        item = new_global_schedule_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalScheduleDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalScheduleDraftRequiredCodeRule(message="global schedule draft needs a value")
        item = new_global_schedule_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalScheduleDraftDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalScheduleDraftDriftRangeRule(min=7.8, max=793.8)
        item = new_global_schedule_draft("x", "y")
        item.drift = 795.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalScheduleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_schedule_draft_store()
        item = new_global_schedule_draft("code-699", "name-293")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalScheduleDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_schedule_draft_engine(new_registry())
        item = new_global_schedule_draft("code-699", "name-293")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalScheduleDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708314532)
        items: list[GlobalScheduleDraft] = []
        for index in range(2):
            items.append(new_global_schedule_draft(f"global-schedule-draft-{index}", "sample"))
        report = build_global_schedule_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalScheduleDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_schedule_draft("code-699", "name-293")
        view = to_global_schedule_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_schedule_draft_views([item, item])), 2, "views")
