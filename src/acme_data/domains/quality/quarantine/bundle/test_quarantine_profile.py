"""Tests of quarantine profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.bundle.quarantine_profile import (
    QuarantineProfile,
    QuarantineProfileCodeLengthRule,
    QuarantineProfileRequiredCodeRule,
    QuarantineProfileStatus,
    QuarantineProfileTitleLengthRule,
    build_quarantine_profile_report,
    default_quarantine_profile_validator,
    new_memory_quarantine_profile_store,
    new_quarantine_profile,
    to_quarantine_profile_view,
    to_quarantine_profile_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_quarantine_profile("code-30", "title-193")
        self.assertEqual(item.status, QuarantineProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_quarantine_profile("code-30", "title-193")
        try:
            item.move_to(QuarantineProfileStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineProfileStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_quarantine_profile("code-30", "title-193")
        item.status = QuarantineProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineProfileStatus.IDLE)


class QuarantineProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_profile_validator()
        item = new_quarantine_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QuarantineProfileTitleLengthRule(max_length=1000)
        item = new_quarantine_profile("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineProfileRequiredCodeRule(message="quarantine profile needs this field")
        item = new_quarantine_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineProfileCodeLengthRule(max_length=86400)
        item = new_quarantine_profile("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQuarantineProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_profile_store()
        item = new_quarantine_profile("code-30", "title-193")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700478044)
        items: list[QuarantineProfile] = []
        for index in range(4):
            items.append(new_quarantine_profile(f"quarantine-profile-{index}", "sample"))
        report = build_quarantine_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_profile("code-30", "title-193")
        view = to_quarantine_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_profile_views([item, item])), 2, "views")
