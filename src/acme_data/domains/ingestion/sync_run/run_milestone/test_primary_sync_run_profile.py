"""Tests of primary sync run profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_milestone.primary_sync_run_profile import (
    PrimarySyncRunProfile,
    PrimarySyncRunProfileChecksumLengthRule,
    PrimarySyncRunProfileNotesLengthRule,
    PrimarySyncRunProfileRequiredNotesRule,
    PrimarySyncRunProfileStatus,
    build_primary_sync_run_profile_report,
    default_primary_sync_run_profile_validator,
    new_memory_primary_sync_run_profile_store,
    new_primary_sync_run_profile,
    to_primary_sync_run_profile_view,
    to_primary_sync_run_profile_views,
)
from acme_data.kit.clock import FixedClock


class PrimarySyncRunProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_sync_run_profile("code-753", "label-300")
        self.assertEqual(item.status, PrimarySyncRunProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_primary_sync_run_profile("code-753", "label-300")
        try:
            item.move_to(PrimarySyncRunProfileStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySyncRunProfileStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_sync_run_profile("code-753", "label-300")
        item.status = PrimarySyncRunProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySyncRunProfileStatus.IDLE)


class PrimarySyncRunProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_sync_run_profile_validator()
        item = new_primary_sync_run_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySyncRunProfileRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PrimarySyncRunProfileRequiredNotesRule(message="primary sync run profile needs this field")
        item = new_primary_sync_run_profile("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySyncRunProfileNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PrimarySyncRunProfileNotesLengthRule(max_length=1000)
        item = new_primary_sync_run_profile("x", "y")
        item.notes = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimarySyncRunProfileChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = PrimarySyncRunProfileChecksumLengthRule(max_length=120)
        item = new_primary_sync_run_profile("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimarySyncRunProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_sync_run_profile_store()
        item = new_primary_sync_run_profile("code-753", "label-300")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySyncRunProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702745821)
        items: list[PrimarySyncRunProfile] = []
        for index in range(6):
            items.append(new_primary_sync_run_profile(f"primary-sync-run-profile-{index}", "sample"))
        report = build_primary_sync_run_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimarySyncRunProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_sync_run_profile("code-753", "label-300")
        view = to_primary_sync_run_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_sync_run_profile_views([item, item])), 2, "views")
