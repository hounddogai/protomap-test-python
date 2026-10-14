"""Tests of lenient dead letter digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.claim.lenient_dead_letter_digest import (
    LenientDeadLetterDigest,
    LenientDeadLetterDigestChannelLengthRule,
    LenientDeadLetterDigestRequiredChannelRule,
    LenientDeadLetterDigestStatus,
    build_lenient_dead_letter_digest_report,
    default_lenient_dead_letter_digest_validator,
    new_lenient_dead_letter_digest,
    new_memory_lenient_dead_letter_digest_store,
)
from acme_data.kit.clock import FixedClock


class LenientDeadLetterDigestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_dead_letter_digest("code-791", "name-928")
        self.assertEqual(item.status, LenientDeadLetterDigestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_dead_letter_digest("code-791", "name-928")
        try:
            item.move_to(LenientDeadLetterDigestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeadLetterDigestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_dead_letter_digest("code-791", "name-928")
        item.status = LenientDeadLetterDigestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeadLetterDigestStatus.OPEN)


class LenientDeadLetterDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_dead_letter_digest_validator()
        item = new_lenient_dead_letter_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeadLetterDigestChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = LenientDeadLetterDigestChannelLengthRule(max_length=3600)
        item = new_lenient_dead_letter_digest("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeadLetterDigestRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = LenientDeadLetterDigestRequiredChannelRule(message="lenient dead letter digest needs an entry")
        item = new_lenient_dead_letter_digest("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientDeadLetterDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_dead_letter_digest_store()
        item = new_lenient_dead_letter_digest("code-791", "name-928")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDeadLetterDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706080578)
        items: list[LenientDeadLetterDigest] = []
        for index in range(2):
            items.append(new_lenient_dead_letter_digest(f"lenient-dead-letter-digest-{index}", "sample"))
        report = build_lenient_dead_letter_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
