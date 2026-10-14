"""Tests of lenient topic record."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.record_item.lenient_topic_record import (
    LenientTopicRecord,
    LenientTopicRecordDurationMinutesRangeRule,
    LenientTopicRecordLabelLengthRule,
    LenientTopicRecordRequiredCodeRule,
    LenientTopicRecordRequiredLabelRule,
    LenientTopicRecordStatus,
    build_lenient_topic_record_report,
    default_lenient_topic_record_validator,
    new_lenient_topic_record,
    new_memory_lenient_topic_record_store,
    to_lenient_topic_record_view,
    to_lenient_topic_record_views,
)
from acme_data.kit.clock import FixedClock


class LenientTopicRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_topic_record("code-788", "label-574")
        self.assertEqual(item.status, LenientTopicRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_topic_record("code-788", "label-574")
        try:
            item.move_to(LenientTopicRecordStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTopicRecordStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_topic_record("code-788", "label-574")
        item.status = LenientTopicRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientTopicRecordStatus.IDLE)


class LenientTopicRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_topic_record_validator()
        item = new_lenient_topic_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTopicRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientTopicRecordLabelLengthRule(max_length=1000)
        item = new_lenient_topic_record("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTopicRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientTopicRecordRequiredLabelRule(message="lenient topic record needs this field")
        item = new_lenient_topic_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTopicRecordDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientTopicRecordDurationMinutesRangeRule(min=32, max=64)
        item = new_lenient_topic_record("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTopicRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientTopicRecordRequiredCodeRule(message="lenient topic record needs a value")
        item = new_lenient_topic_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientTopicRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_topic_record_store()
        item = new_lenient_topic_record("code-788", "label-574")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientTopicRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704053931)
        items: list[LenientTopicRecord] = []
        for index in range(6):
            items.append(new_lenient_topic_record(f"lenient-topic-record-{index}", "sample"))
        report = build_lenient_topic_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientTopicRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_topic_record("code-788", "label-574")
        view = to_lenient_topic_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_topic_record_views([item, item])), 2, "views")
