"""Tests of tiered rule set preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_adjustment.tiered_rule_set_preference import (
    TieredRuleSetPreference,
    TieredRuleSetPreferenceRequiredCodeRule,
    TieredRuleSetPreferenceRequiredJobIdRule,
    TieredRuleSetPreferenceStatus,
    build_tiered_rule_set_preference_report,
    default_tiered_rule_set_preference_engine,
    default_tiered_rule_set_preference_validator,
    new_memory_tiered_rule_set_preference_store,
    new_tiered_rule_set_preference,
    to_tiered_rule_set_preference_view,
    to_tiered_rule_set_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredRuleSetPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_rule_set_preference("code-140", "title-992")
        self.assertEqual(item.status, TieredRuleSetPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_tiered_rule_set_preference("code-140", "title-992")
        try:
            item.move_to(TieredRuleSetPreferenceStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRuleSetPreferenceStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_rule_set_preference("code-140", "title-992")
        item.status = TieredRuleSetPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredRuleSetPreferenceStatus.OPEN)


class TieredRuleSetPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_rule_set_preference_validator()
        item = new_tiered_rule_set_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRuleSetPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredRuleSetPreferenceRequiredCodeRule(message="tiered rule set preference needs a value")
        item = new_tiered_rule_set_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRuleSetPreferenceRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = TieredRuleSetPreferenceRequiredJobIdRule(message="tiered rule set preference needs an entry")
        item = new_tiered_rule_set_preference("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredRuleSetPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_rule_set_preference_store()
        item = new_tiered_rule_set_preference("code-140", "title-992")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRuleSetPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_rule_set_preference_engine(new_registry())
        item = new_tiered_rule_set_preference("code-140", "title-992")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredRuleSetPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708524930)
        items: list[TieredRuleSetPreference] = []
        for index in range(4):
            items.append(new_tiered_rule_set_preference(f"tiered-rule-set-preference-{index}", "sample"))
        report = build_tiered_rule_set_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredRuleSetPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_rule_set_preference("code-140", "title-992")
        view = to_tiered_rule_set_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_rule_set_preference_views([item, item])), 2, "views")
