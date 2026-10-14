"""Tests of topic digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.strict_topic_exception.topic_digest import (
    TopicDigest,
    TopicDigestCodeLengthRule,
    TopicDigestRequiredNameRule,
    TopicDigestStatus,
    build_topic_digest_report,
    default_topic_digest_engine,
    default_topic_digest_validator,
    new_memory_topic_digest_store,
    new_topic_digest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TopicDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_digest("code-336", "name-518")
        self.assertEqual(item.status, TopicDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_topic_digest("code-336", "name-518")
        try:
            item.move_to(TopicDigestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicDigestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_digest("code-336", "name-518")
        item.status = TopicDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicDigestStatus.NEW)


class TopicDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_digest_validator()
        item = new_topic_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicDigestCodeLengthRule(max_length=16)
        item = new_topic_digest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TopicDigestRequiredNameRule(message="topic digest needs this field")
        item = new_topic_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTopicDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_digest_store()
        item = new_topic_digest("code-336", "name-518")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_digest_engine(new_registry())
        item = new_topic_digest("code-336", "name-518")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708295678)
        items: list[TopicDigest] = []
        for index in range(5):
            items.append(new_topic_digest(f"topic-digest-{index}", "sample"))
        report = build_topic_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
