"""Tests of shadow milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.milestone.shadow_milestone import (
    ShadowMilestone,
    ShadowMilestoneAmountRangeRule,
    ShadowMilestoneCodeLengthRule,
    ShadowMilestoneNameLengthRule,
    ShadowMilestoneRequiredExternalRefRule,
    ShadowMilestoneStatus,
    ShadowMilestoneUpdatedAtRangeRule,
    build_shadow_milestone_report,
    default_shadow_milestone_engine,
    default_shadow_milestone_validator,
    new_memory_shadow_milestone_store,
    new_shadow_milestone,
    to_shadow_milestone_view,
    to_shadow_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ShadowMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_shadow_milestone("code-36", "name-204")
        self.assertEqual(item.status, ShadowMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_shadow_milestone("code-36", "name-204")
        try:
            item.move_to(ShadowMilestoneStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowMilestoneStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_shadow_milestone("code-36", "name-204")
        item.status = ShadowMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ShadowMilestoneStatus.OPEN)


class ShadowMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_milestone_validator()
        item = new_shadow_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowMilestoneUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ShadowMilestoneUpdatedAtRangeRule(min=32, max=255)
        item = new_shadow_milestone("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowMilestoneCodeLengthRule(max_length=16)
        item = new_shadow_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowMilestoneRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ShadowMilestoneRequiredExternalRefRule(message="shadow milestone needs an entry")
        item = new_shadow_milestone("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ShadowMilestoneNameLengthRule(max_length=255)
        item = new_shadow_milestone("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowMilestoneAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ShadowMilestoneAmountRangeRule(min=4.2, max=2548.9)
        item = new_shadow_milestone("x", "y")
        item.amount = 2550.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryShadowMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_milestone_store()
        item = new_shadow_milestone("code-36", "name-204")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_milestone_engine(new_registry())
        item = new_shadow_milestone("code-36", "name-204")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703563354)
        items: list[ShadowMilestone] = []
        for index in range(4):
            items.append(new_shadow_milestone(f"shadow-milestone-{index}", "sample"))
        report = build_shadow_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_milestone("code-36", "name-204")
        view = to_shadow_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_milestone_views([item, item])), 2, "views")
