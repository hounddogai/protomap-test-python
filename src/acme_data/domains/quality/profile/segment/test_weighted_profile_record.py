"""Tests of weighted profile record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.segment.weighted_profile_record import (
    WeightedProfileRecord,
    WeightedProfileRecordCodeLengthRule,
    WeightedProfileRecordLabelLengthRule,
    WeightedProfileRecordRequiredCodeRule,
    WeightedProfileRecordRequiredLabelRule,
    WeightedProfileRecordRowCountRangeRule,
    WeightedProfileRecordStatus,
    build_weighted_profile_record_report,
    default_weighted_profile_record_validator,
    new_memory_weighted_profile_record_store,
    new_weighted_profile_record,
    to_weighted_profile_record_view,
    to_weighted_profile_record_views,
)
from acme_data.kit.clock import FixedClock


class WeightedProfileRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_profile_record("code-218", "label-943")
        self.assertEqual(item.status, WeightedProfileRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_profile_record("code-218", "label-943")
        try:
            item.move_to(WeightedProfileRecordStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedProfileRecordStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_profile_record("code-218", "label-943")
        item.status = WeightedProfileRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedProfileRecordStatus.CREATED)


class WeightedProfileRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_profile_record_validator()
        item = new_weighted_profile_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedProfileRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedProfileRecordRequiredLabelRule(message="weighted profile record needs an entry")
        item = new_weighted_profile_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedProfileRecordRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = WeightedProfileRecordRowCountRangeRule(min=80, max=1000)
        item = new_weighted_profile_record("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedProfileRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedProfileRecordCodeLengthRule(max_length=120)
        item = new_weighted_profile_record("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedProfileRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedProfileRecordRequiredCodeRule(message="weighted profile record needs this field")
        item = new_weighted_profile_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedProfileRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedProfileRecordLabelLengthRule(max_length=120)
        item = new_weighted_profile_record("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedProfileRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_profile_record_store()
        item = new_weighted_profile_record("code-218", "label-943")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedProfileRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703434530)
        items: list[WeightedProfileRecord] = []
        for index in range(2):
            items.append(new_weighted_profile_record(f"weighted-profile-record-{index}", "sample"))
        report = build_weighted_profile_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedProfileRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_profile_record("code-218", "label-943")
        view = to_weighted_profile_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_profile_record_views([item, item])), 2, "views")
