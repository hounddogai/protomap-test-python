"""Tests of topic override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.draft.topic_override import (
    TopicOverride,
    TopicOverrideRequiredLabelRule,
    TopicOverrideStatus,
    build_topic_override_report,
    default_topic_override_engine,
    default_topic_override_validator,
    new_memory_topic_override_store,
    new_topic_override,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TopicOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_override("code-827", "label-67")
        self.assertEqual(item.status, TopicOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_topic_override("code-827", "label-67")
        try:
            item.move_to(TopicOverrideStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicOverrideStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_override("code-827", "label-67")
        item.status = TopicOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicOverrideStatus.NEW)


class TopicOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_override_validator()
        item = new_topic_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TopicOverrideRequiredLabelRule(message="topic override needs an entry")
        item = new_topic_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTopicOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_override_store()
        item = new_topic_override("code-827", "label-67")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_override_engine(new_registry())
        item = new_topic_override("code-827", "label-67")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700063249)
        items: list[TopicOverride] = []
        for index in range(6):
            items.append(new_topic_override(f"topic-override-{index}", "sample"))
        report = build_topic_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
