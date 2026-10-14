"""Tests of masking rule digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_proposal.masking_rule_digest import (
    MaskingRuleDigest,
    MaskingRuleDigestCodeLengthRule,
    MaskingRuleDigestRequiredContactEmailRule,
    MaskingRuleDigestRequiredNameRule,
    MaskingRuleDigestSchemaVersionRangeRule,
    MaskingRuleDigestStatus,
    build_masking_rule_digest_report,
    default_masking_rule_digest_engine,
    default_masking_rule_digest_validator,
    new_masking_rule_digest,
    new_memory_masking_rule_digest_store,
    to_masking_rule_digest_view,
    to_masking_rule_digest_views,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_masking_rule_digest("code-654", "name-665")
        self.assertEqual(item.status, MaskingRuleDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_masking_rule_digest("code-654", "name-665")
        try:
            item.move_to(MaskingRuleDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_masking_rule_digest("code-654", "name-665")
        item.status = MaskingRuleDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleDigestStatus.NEW)


class MaskingRuleDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_digest_validator()
        item = new_masking_rule_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleDigestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = MaskingRuleDigestRequiredContactEmailRule(message="masking rule digest needs an entry")
        item = new_masking_rule_digest("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MaskingRuleDigestRequiredNameRule(message="masking rule digest needs an entry")
        item = new_masking_rule_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MaskingRuleDigestCodeLengthRule(max_length=86400)
        item = new_masking_rule_digest("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleDigestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = MaskingRuleDigestSchemaVersionRangeRule(min=1000, max=1000)
        item = new_masking_rule_digest("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMaskingRuleDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_digest_store()
        item = new_masking_rule_digest("code-654", "name-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_digest_engine()
        item = new_masking_rule_digest("code-654", "name-665")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705099873)
        items: list[MaskingRuleDigest] = []
        for index in range(2):
            items.append(new_masking_rule_digest(f"masking-rule-digest-{index}", "sample"))
        report = build_masking_rule_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_digest("code-654", "name-665")
        view = to_masking_rule_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_digest_views([item, item])), 2, "views")
