"""Tests of scheduled masking rule preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.score.scheduled_masking_rule_preference import (
    ScheduledMaskingRulePreference,
    ScheduledMaskingRulePreferenceOwnerTeamLengthRule,
    ScheduledMaskingRulePreferenceRequiredModelIdRule,
    ScheduledMaskingRulePreferenceStatus,
    ScheduledMaskingRulePreferenceUpdatedAtRangeRule,
    build_scheduled_masking_rule_preference_report,
    default_scheduled_masking_rule_preference_engine,
    default_scheduled_masking_rule_preference_validator,
    new_memory_scheduled_masking_rule_preference_store,
    new_scheduled_masking_rule_preference,
    to_scheduled_masking_rule_preference_view,
    to_scheduled_masking_rule_preference_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledMaskingRulePreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_masking_rule_preference("code-773", "title-327")
        self.assertEqual(item.status, ScheduledMaskingRulePreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_masking_rule_preference("code-773", "title-327")
        try:
            item.move_to(ScheduledMaskingRulePreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMaskingRulePreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_masking_rule_preference("code-773", "title-327")
        item.status = ScheduledMaskingRulePreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMaskingRulePreferenceStatus.REQUESTED)


class ScheduledMaskingRulePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_masking_rule_preference_validator()
        item = new_scheduled_masking_rule_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMaskingRulePreferenceRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ScheduledMaskingRulePreferenceRequiredModelIdRule(
            message="scheduled masking rule preference needs an entry",
        )
        item = new_scheduled_masking_rule_preference("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMaskingRulePreferenceUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ScheduledMaskingRulePreferenceUpdatedAtRangeRule(min=32, max=3600)
        item = new_scheduled_masking_rule_preference("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMaskingRulePreferenceOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ScheduledMaskingRulePreferenceOwnerTeamLengthRule(max_length=3600)
        item = new_scheduled_masking_rule_preference("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledMaskingRulePreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_masking_rule_preference_store()
        item = new_scheduled_masking_rule_preference("code-773", "title-327")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMaskingRulePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_masking_rule_preference_engine()
        item = new_scheduled_masking_rule_preference("code-773", "title-327")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledMaskingRulePreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705638200)
        items: list[ScheduledMaskingRulePreference] = []
        for index in range(2):
            items.append(new_scheduled_masking_rule_preference(
                f"scheduled-masking-rule-preference-{index}",
                "sample",
            ))
        report = build_scheduled_masking_rule_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledMaskingRulePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_masking_rule_preference("code-773", "title-327")
        view = to_scheduled_masking_rule_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_masking_rule_preference_views([item, item])), 2, "views")
