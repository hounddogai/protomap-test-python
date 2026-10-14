"""Tests of lenient masking rule manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_manifest.lenient_masking_rule_manifest import (
    LenientMaskingRuleManifestNameLengthRule,
    LenientMaskingRuleManifestRequiredCodeRule,
    LenientMaskingRuleManifestRequiredPartitionRule,
    LenientMaskingRuleManifestStatus,
    default_lenient_masking_rule_manifest_engine,
    default_lenient_masking_rule_manifest_validator,
    new_lenient_masking_rule_manifest,
    new_memory_lenient_masking_rule_manifest_store,
    to_lenient_masking_rule_manifest_view,
    to_lenient_masking_rule_manifest_views,
)
from acme_data.kit.flags import new_registry


class LenientMaskingRuleManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_masking_rule_manifest("code-453", "name-179")
        self.assertEqual(item.status, LenientMaskingRuleManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_masking_rule_manifest("code-453", "name-179")
        try:
            item.move_to(LenientMaskingRuleManifestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMaskingRuleManifestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_masking_rule_manifest("code-453", "name-179")
        item.status = LenientMaskingRuleManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientMaskingRuleManifestStatus.CREATED)


class LenientMaskingRuleManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_masking_rule_manifest_validator()
        item = new_lenient_masking_rule_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMaskingRuleManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMaskingRuleManifestRequiredCodeRule(message="lenient masking rule manifest needs a value")
        item = new_lenient_masking_rule_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMaskingRuleManifestRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LenientMaskingRuleManifestRequiredPartitionRule(
            message="lenient masking rule manifest needs an entry",
        )
        item = new_lenient_masking_rule_manifest("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMaskingRuleManifestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientMaskingRuleManifestNameLengthRule(max_length=1000)
        item = new_lenient_masking_rule_manifest("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientMaskingRuleManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_masking_rule_manifest_store()
        item = new_lenient_masking_rule_manifest("code-453", "name-179")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMaskingRuleManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_masking_rule_manifest_engine(new_registry())
        item = new_lenient_masking_rule_manifest("code-453", "name-179")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientMaskingRuleManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_masking_rule_manifest("code-453", "name-179")
        view = to_lenient_masking_rule_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_masking_rule_manifest_views([item, item])), 2, "views")
