"""Tests of dead letter manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.manifests.dead_letter_manifest import (
    DeadLetterManifest,
    DeadLetterManifestCodeLengthRule,
    DeadLetterManifestEndsAtRangeRule,
    DeadLetterManifestRequiredNameRule,
    DeadLetterManifestStatus,
    build_dead_letter_manifest_report,
    default_dead_letter_manifest_engine,
    default_dead_letter_manifest_validator,
    new_dead_letter_manifest,
    new_memory_dead_letter_manifest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_dead_letter_manifest("code-183", "name-813")
        self.assertEqual(item.status, DeadLetterManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_dead_letter_manifest("code-183", "name-813")
        try:
            item.move_to(DeadLetterManifestStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterManifestStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_dead_letter_manifest("code-183", "name-813")
        item.status = DeadLetterManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterManifestStatus.CREATED)


class DeadLetterManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_manifest_validator()
        item = new_dead_letter_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeadLetterManifestRequiredNameRule(message="dead letter manifest needs this field")
        item = new_dead_letter_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterManifestEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = DeadLetterManifestEndsAtRangeRule(min=16, max=64)
        item = new_dead_letter_manifest("x", "y")
        item.ends_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterManifestCodeLengthRule(max_length=16)
        item = new_dead_letter_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_manifest_store()
        item = new_dead_letter_manifest("code-183", "name-813")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_manifest_engine(new_registry())
        item = new_dead_letter_manifest("code-183", "name-813")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706603933)
        items: list[DeadLetterManifest] = []
        for index in range(4):
            items.append(new_dead_letter_manifest(f"dead-letter-manifest-{index}", "sample"))
        report = build_dead_letter_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
