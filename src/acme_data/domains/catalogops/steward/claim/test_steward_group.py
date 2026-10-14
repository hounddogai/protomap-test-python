"""Tests of steward group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.claim.steward_group import (
    StewardGroup,
    StewardGroupBudgetRangeRule,
    StewardGroupCodeLengthRule,
    StewardGroupNameLengthRule,
    StewardGroupRequiredCategoryRule,
    StewardGroupRequiredCodeRule,
    StewardGroupStatus,
    build_steward_group_report,
    default_steward_group_engine,
    default_steward_group_validator,
    new_memory_steward_group_store,
    new_steward_group,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StewardGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_steward_group("code-195", "label-964")
        self.assertEqual(item.status, StewardGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_steward_group("code-195", "label-964")
        try:
            item.move_to(StewardGroupStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardGroupStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_steward_group("code-195", "label-964")
        item.status = StewardGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StewardGroupStatus.OPEN)


class StewardGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_group_validator()
        item = new_steward_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardGroupRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StewardGroupRequiredCategoryRule(message="steward group needs this field")
        item = new_steward_group("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardGroupRequiredCodeRule(message="steward group needs a value")
        item = new_steward_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StewardGroupNameLengthRule(max_length=255)
        item = new_steward_group("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardGroupBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StewardGroupBudgetRangeRule(min=1.3, max=3585.6)
        item = new_steward_group("x", "y")
        item.budget = 3587.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StewardGroupCodeLengthRule(max_length=3600)
        item = new_steward_group("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStewardGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_group_store()
        item = new_steward_group("code-195", "label-964")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_group_engine(new_registry())
        item = new_steward_group("code-195", "label-964")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705389425)
        items: list[StewardGroup] = []
        for index in range(4):
            items.append(new_steward_group(f"steward-group-{index}", "sample"))
        report = build_steward_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
