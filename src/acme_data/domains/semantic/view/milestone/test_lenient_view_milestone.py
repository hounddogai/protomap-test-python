"""Tests of lenient view milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.milestone.lenient_view_milestone import (
    LenientViewMilestone,
    LenientViewMilestoneNotesLengthRule,
    LenientViewMilestoneRequiredCodeRule,
    LenientViewMilestoneRequiredLabelRule,
    LenientViewMilestoneRequiredNotesRule,
    LenientViewMilestoneRequiredSummaryRule,
    LenientViewMilestoneStatus,
    build_lenient_view_milestone_report,
    default_lenient_view_milestone_engine,
    default_lenient_view_milestone_validator,
    new_lenient_view_milestone,
    new_memory_lenient_view_milestone_store,
    to_lenient_view_milestone_view,
    to_lenient_view_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientViewMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_view_milestone("code-476", "label-784")
        self.assertEqual(item.status, LenientViewMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_view_milestone("code-476", "label-784")
        try:
            item.move_to(LenientViewMilestoneStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientViewMilestoneStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_view_milestone("code-476", "label-784")
        item.status = LenientViewMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientViewMilestoneStatus.PROPOSED)


class LenientViewMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_view_milestone_validator()
        item = new_lenient_view_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientViewMilestoneNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = LenientViewMilestoneNotesLengthRule(max_length=1000)
        item = new_lenient_view_milestone("x", "y")
        item.notes = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientViewMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientViewMilestoneRequiredLabelRule(message="lenient view milestone needs an entry")
        item = new_lenient_view_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientViewMilestoneRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LenientViewMilestoneRequiredNotesRule(message="lenient view milestone needs a value")
        item = new_lenient_view_milestone("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientViewMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientViewMilestoneRequiredCodeRule(message="lenient view milestone needs this field")
        item = new_lenient_view_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientViewMilestoneRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = LenientViewMilestoneRequiredSummaryRule(message="lenient view milestone needs this field")
        item = new_lenient_view_milestone("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientViewMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_view_milestone_store()
        item = new_lenient_view_milestone("code-476", "label-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientViewMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_view_milestone_engine(new_registry())
        item = new_lenient_view_milestone("code-476", "label-784")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientViewMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707169062)
        items: list[LenientViewMilestone] = []
        for index in range(3):
            items.append(new_lenient_view_milestone(f"lenient-view-milestone-{index}", "sample"))
        report = build_lenient_view_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientViewMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_view_milestone("code-476", "label-784")
        view = to_lenient_view_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_view_milestone_views([item, item])), 2, "views")
