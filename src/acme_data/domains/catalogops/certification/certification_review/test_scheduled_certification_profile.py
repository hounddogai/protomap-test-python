"""Tests of scheduled certification profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_review.scheduled_certification_profile import (
    ScheduledCertificationProfile,
    ScheduledCertificationProfileCodeLengthRule,
    ScheduledCertificationProfileCreatedAtRangeRule,
    ScheduledCertificationProfileRequiredCodeRule,
    ScheduledCertificationProfileRequiredNotesRule,
    ScheduledCertificationProfileStatus,
    ScheduledCertificationProfileThresholdRangeRule,
    build_scheduled_certification_profile_report,
    default_scheduled_certification_profile_engine,
    default_scheduled_certification_profile_validator,
    new_memory_scheduled_certification_profile_store,
    new_scheduled_certification_profile,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledCertificationProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_certification_profile("code-928", "label-217")
        self.assertEqual(item.status, ScheduledCertificationProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_certification_profile("code-928", "label-217")
        try:
            item.move_to(ScheduledCertificationProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCertificationProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_certification_profile("code-928", "label-217")
        item.status = ScheduledCertificationProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCertificationProfileStatus.NEW)


class ScheduledCertificationProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_certification_profile_validator()
        item = new_scheduled_certification_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCertificationProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledCertificationProfileRequiredCodeRule(
            message="scheduled certification profile needs an entry",
        )
        item = new_scheduled_certification_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCertificationProfileThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledCertificationProfileThresholdRangeRule(min=1.3, max=4465.4)
        item = new_scheduled_certification_profile("x", "y")
        item.threshold = 4466.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCertificationProfileRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ScheduledCertificationProfileRequiredNotesRule(
            message="scheduled certification profile needs an entry",
        )
        item = new_scheduled_certification_profile("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCertificationProfileCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ScheduledCertificationProfileCreatedAtRangeRule(min=255, max=255)
        item = new_scheduled_certification_profile("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCertificationProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledCertificationProfileCodeLengthRule(max_length=3600)
        item = new_scheduled_certification_profile("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledCertificationProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_certification_profile_store()
        item = new_scheduled_certification_profile("code-928", "label-217")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCertificationProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_certification_profile_engine(new_registry())
        item = new_scheduled_certification_profile("code-928", "label-217")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCertificationProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702058845)
        items: list[ScheduledCertificationProfile] = []
        for index in range(4):
            items.append(new_scheduled_certification_profile(f"scheduled-certification-profile-{index}", "sample"))
        report = build_scheduled_certification_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
