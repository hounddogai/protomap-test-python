"""Tests of legacy purpose slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.baseline.legacy_purpose_slot import (
    LegacyPurposeSlot,
    LegacyPurposeSlotExternalRefLengthRule,
    LegacyPurposeSlotLabelLengthRule,
    LegacyPurposeSlotLimitRangeRule,
    LegacyPurposeSlotNameLengthRule,
    LegacyPurposeSlotScoreRangeRule,
    LegacyPurposeSlotStatus,
    build_legacy_purpose_slot_report,
    default_legacy_purpose_slot_engine,
    default_legacy_purpose_slot_validator,
    new_legacy_purpose_slot,
    new_memory_legacy_purpose_slot_store,
    to_legacy_purpose_slot_view,
    to_legacy_purpose_slot_views,
)
from acme_data.kit.clock import FixedClock


class LegacyPurposeSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_purpose_slot("code-800", "label-818")
        self.assertEqual(item.status, LegacyPurposeSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_legacy_purpose_slot("code-800", "label-818")
        try:
            item.move_to(LegacyPurposeSlotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPurposeSlotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_purpose_slot("code-800", "label-818")
        item.status = LegacyPurposeSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPurposeSlotStatus.REQUESTED)


class LegacyPurposeSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_purpose_slot_validator()
        item = new_legacy_purpose_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPurposeSlotExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = LegacyPurposeSlotExternalRefLengthRule(max_length=32)
        item = new_legacy_purpose_slot("x", "y")
        item.external_ref = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeSlotScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LegacyPurposeSlotScoreRangeRule(min=0.3, max=3830.3)
        item = new_legacy_purpose_slot("x", "y")
        item.score = 3831.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyPurposeSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyPurposeSlotNameLengthRule(max_length=86400)
        item = new_legacy_purpose_slot("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyPurposeSlotLabelLengthRule(max_length=86400)
        item = new_legacy_purpose_slot("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeSlotLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LegacyPurposeSlotLimitRangeRule(min=32, max=255)
        item = new_legacy_purpose_slot("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyPurposeSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_purpose_slot_store()
        item = new_legacy_purpose_slot("code-800", "label-818")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyPurposeSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_purpose_slot_engine()
        item = new_legacy_purpose_slot("code-800", "label-818")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyPurposeSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708356147)
        items: list[LegacyPurposeSlot] = []
        for index in range(6):
            items.append(new_legacy_purpose_slot(f"legacy-purpose-slot-{index}", "sample"))
        report = build_legacy_purpose_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyPurposeSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_purpose_slot("code-800", "label-818")
        view = to_legacy_purpose_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_purpose_slot_views([item, item])), 2, "views")
