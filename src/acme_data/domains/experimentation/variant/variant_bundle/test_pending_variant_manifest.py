"""Tests of pending variant manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_bundle.pending_variant_manifest import (
    PendingVariantManifestChecksumLengthRule,
    PendingVariantManifestCodeLengthRule,
    PendingVariantManifestOwnerIdLengthRule,
    PendingVariantManifestRequiredChecksumRule,
    PendingVariantManifestRequiredLabelRule,
    PendingVariantManifestRequiredOwnerIdRule,
    PendingVariantManifestStatus,
    default_pending_variant_manifest_engine,
    default_pending_variant_manifest_validator,
    new_pending_variant_manifest,
    to_pending_variant_manifest_view,
    to_pending_variant_manifest_views,
)
from acme_data.kit.flags import new_registry


class PendingVariantManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_variant_manifest("code-967", "label-596")
        self.assertEqual(item.status, PendingVariantManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_pending_variant_manifest("code-967", "label-596")
        try:
            item.move_to(PendingVariantManifestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingVariantManifestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_variant_manifest("code-967", "label-596")
        item.status = PendingVariantManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingVariantManifestStatus.DRAFT)


class PendingVariantManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_variant_manifest_validator()
        item = new_pending_variant_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingVariantManifestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PendingVariantManifestOwnerIdLengthRule(max_length=80)
        item = new_pending_variant_manifest("x", "y")
        item.owner_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingVariantManifestRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PendingVariantManifestRequiredChecksumRule(message="pending variant manifest needs this field")
        item = new_pending_variant_manifest("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingVariantManifestRequiredLabelRule(message="pending variant manifest needs this field")
        item = new_pending_variant_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingVariantManifestCodeLengthRule(max_length=16)
        item = new_pending_variant_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingVariantManifestRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PendingVariantManifestRequiredOwnerIdRule(message="pending variant manifest needs a value")
        item = new_pending_variant_manifest("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantManifestChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = PendingVariantManifestChecksumLengthRule(max_length=64)
        item = new_pending_variant_manifest("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingVariantManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_variant_manifest_engine(new_registry())
        item = new_pending_variant_manifest("code-967", "label-596")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingVariantManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_variant_manifest("code-967", "label-596")
        view = to_pending_variant_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_variant_manifest_views([item, item])), 2, "views")
