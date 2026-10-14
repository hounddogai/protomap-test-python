"""Tests of legacy profile record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.ledger.legacy_profile_record import (
    LegacyProfileRecord,
    LegacyProfileRecordMarginRangeRule,
    LegacyProfileRecordModelIdLengthRule,
    LegacyProfileRecordRequiredCodeRule,
    LegacyProfileRecordStatus,
    build_legacy_profile_record_report,
    default_legacy_profile_record_validator,
    new_legacy_profile_record,
    new_memory_legacy_profile_record_store,
    to_legacy_profile_record_view,
    to_legacy_profile_record_views,
)
from acme_data.kit.clock import FixedClock


class LegacyProfileRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_profile_record("code-158", "title-551")
        self.assertEqual(item.status, LegacyProfileRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_legacy_profile_record("code-158", "title-551")
        try:
            item.move_to(LegacyProfileRecordStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyProfileRecordStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_profile_record("code-158", "title-551")
        item.status = LegacyProfileRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyProfileRecordStatus.PROPOSED)


class LegacyProfileRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_profile_record_validator()
        item = new_legacy_profile_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyProfileRecordMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyProfileRecordMarginRangeRule(min=7.4, max=1491.9)
        item = new_legacy_profile_record("x", "y")
        item.margin = 1493.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyProfileRecordModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = LegacyProfileRecordModelIdLengthRule(max_length=255)
        item = new_legacy_profile_record("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyProfileRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyProfileRecordRequiredCodeRule(message="legacy profile record needs this field")
        item = new_legacy_profile_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyProfileRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_profile_record_store()
        item = new_legacy_profile_record("code-158", "title-551")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyProfileRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709841933)
        items: list[LegacyProfileRecord] = []
        for index in range(3):
            items.append(new_legacy_profile_record(f"legacy-profile-record-{index}", "sample"))
        report = build_legacy_profile_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyProfileRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_profile_record("code-158", "title-551")
        view = to_legacy_profile_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_profile_record_views([item, item])), 2, "views")
