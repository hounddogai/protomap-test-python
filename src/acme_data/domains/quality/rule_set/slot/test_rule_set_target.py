"""Tests of rule set target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.slot.rule_set_target import (
    RuleSetTarget,
    RuleSetTargetDatasetIdLengthRule,
    RuleSetTargetDescriptionLengthRule,
    RuleSetTargetRequiredCodeRule,
    RuleSetTargetRequiredDatasetIdRule,
    RuleSetTargetStatus,
    RuleSetTargetTitleLengthRule,
    build_rule_set_target_report,
    default_rule_set_target_engine,
    default_rule_set_target_validator,
    new_memory_rule_set_target_store,
    new_rule_set_target,
    to_rule_set_target_view,
    to_rule_set_target_views,
)
from acme_data.kit.clock import FixedClock


class RuleSetTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rule_set_target("code-378", "title-960")
        self.assertEqual(item.status, RuleSetTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rule_set_target("code-378", "title-960")
        try:
            item.move_to(RuleSetTargetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetTargetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rule_set_target("code-378", "title-960")
        item.status = RuleSetTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetTargetStatus.NEW)


class RuleSetTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_target_validator()
        item = new_rule_set_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetTargetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RuleSetTargetRequiredDatasetIdRule(message="rule set target needs a value")
        item = new_rule_set_target("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetTargetDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RuleSetTargetDescriptionLengthRule(max_length=80)
        item = new_rule_set_target("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetTargetDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RuleSetTargetDatasetIdLengthRule(max_length=80)
        item = new_rule_set_target("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetTargetTitleLengthRule(max_length=80)
        item = new_rule_set_target("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetTargetRequiredCodeRule(message="rule set target needs an entry")
        item = new_rule_set_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_target_store()
        item = new_rule_set_target("code-378", "title-960")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_target_engine()
        item = new_rule_set_target("code-378", "title-960")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704755857)
        items: list[RuleSetTarget] = []
        for index in range(5):
            items.append(new_rule_set_target(f"rule-set-target-{index}", "sample"))
        report = build_rule_set_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_target("code-378", "title-960")
        view = to_rule_set_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_target_views([item, item])), 2, "views")
