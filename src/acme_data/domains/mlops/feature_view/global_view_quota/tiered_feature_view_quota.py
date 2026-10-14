"""Tiered feature view quotas: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_tier.legacy_evaluation_ledger import (
    classify_legacy_evaluation_ledger,
)
from acme_data.domains.mlops.evaluation.evaluation_tier.manual_evaluation_tier import ManualEvaluationTier
from acme_data.domains.mlops.shadow.override_item.shadow_claim import shadow_claim_weight
from acme_data.domains.mlops.shadow.override_item.shadow_draft import ShadowDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredFeatureViewQuotaStatus(StrEnum):
    """Where a tiered feature view quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredFeatureViewQuota:
    """The record of a tiered feature view quota and its current status."""

    code: str
    title: str
    external_ref: str
    model_id: str
    attributes: dict[str, str]
    channel: str
    region: str
    null_ratio: float
    created_at: int
    status: TieredFeatureViewQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredFeatureViewQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredFeatureViewQuotaStatus) -> bool:
        match self.status:
            case TieredFeatureViewQuotaStatus.REQUESTED:
                match next_:
                    case TieredFeatureViewQuotaStatus.GRANTED | TieredFeatureViewQuotaStatus.EXPIRED:
                        return True
                return False
            case TieredFeatureViewQuotaStatus.GRANTED:
                match next_:
                    case TieredFeatureViewQuotaStatus.REVOKED | TieredFeatureViewQuotaStatus.EXPIRED:
                        return True
                return False
            case TieredFeatureViewQuotaStatus.REVOKED:
                match next_:
                    case TieredFeatureViewQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredFeatureViewQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered feature view quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered feature view quota'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.null_ratio - float(self.created_at), 2)

    def copy(self) -> TieredFeatureViewQuota:
        return TieredFeatureViewQuota(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            model_id=self.model_id,
            attributes=self.attributes,
            channel=self.channel,
            region=self.region,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_feature_view_quota(code: str, title: str) -> TieredFeatureViewQuota:
    """Starts a tiered feature view quota in status requested."""
    return TieredFeatureViewQuota(
        code=code,
        title=title,
        external_ref="",
        model_id="",
        attributes={},
        channel="",
        region="",
        null_ratio=0.0,
        created_at=0,
        status=TieredFeatureViewQuotaStatus.REQUESTED,
    )


class TieredFeatureViewQuotaRule(Protocol):
    """A rule a tiered feature view quota must pass. Check returns its problems, or none."""

    def check(self, item: TieredFeatureViewQuota) -> list[str]: ...


@dataclass
class TieredFeatureViewQuotaRequiredTitleRule:
    message: str

    def check(self, item: TieredFeatureViewQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredFeatureViewQuotaTitleLengthRule:
    max_length: int

    def check(self, item: TieredFeatureViewQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredFeatureViewQuotaAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TieredFeatureViewQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class TieredFeatureViewQuotaRequiredCodeRule:
    message: str

    def check(self, item: TieredFeatureViewQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredFeatureViewQuotaNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredFeatureViewQuota) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredFeatureViewQuotaValidator:
    """Runs every rule of a tiered feature view quota."""

    rules: list[TieredFeatureViewQuotaRule]

    def validate(self, item: TieredFeatureViewQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredFeatureViewQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredFeatureViewQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_feature_view_quota_validator() -> TieredFeatureViewQuotaValidator:
    return TieredFeatureViewQuotaValidator(
        rules=[TieredFeatureViewQuotaRequiredTitleRule(message="tiered feature view quota needs this field"), TieredFeatureViewQuotaTitleLengthRule(max_length=80), TieredFeatureViewQuotaAllowedTitleRule(allowed=["global"]), TieredFeatureViewQuotaRequiredCodeRule(message="tiered feature view quota needs an entry"), TieredFeatureViewQuotaNullRatioRangeRule(min=9.9, max=1328.5)],
    )


class TieredFeatureViewQuotaStore(Protocol):
    """Keeps tiered feature view quotas by code."""

    def find(self, code: str) -> TieredFeatureViewQuota | None: ...

    def save(self, item: TieredFeatureViewQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredFeatureViewQuota]: ...


@dataclass
class MemoryTieredFeatureViewQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredFeatureViewQuota]
    order: list[str]

    def find(self, code: str) -> TieredFeatureViewQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredFeatureViewQuota) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[TieredFeatureViewQuota]:
        out: list[TieredFeatureViewQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_feature_view_quota_store() -> TieredFeatureViewQuotaStore:
    return MemoryTieredFeatureViewQuotaStore(items={}, order=[])


@dataclass
class CachedTieredFeatureViewQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredFeatureViewQuotaStore
    entries: dict[str, TieredFeatureViewQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredFeatureViewQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredFeatureViewQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredFeatureViewQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredFeatureViewQuota]:
        return self.inner.list()


def new_cached_tiered_feature_view_quota_store(
    inner: MemoryTieredFeatureViewQuotaStore,
    ttl: int,
    clock: Clock,
) -> TieredFeatureViewQuotaStore:
    return CachedTieredFeatureViewQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredFeatureViewQuotaQuery:
    """Selects tiered feature view quotas. Empty fields match all."""

    channel: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredFeatureViewQuota) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredFeatureViewQuota]) -> list[TieredFeatureViewQuota]:
        matched: list[TieredFeatureViewQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_feature_view_quotas(
    store: TieredFeatureViewQuotaStore,
    query: TieredFeatureViewQuotaQuery,
) -> list[TieredFeatureViewQuota]:
    return query.apply(store.list())


@dataclass
class TieredFeatureViewQuotaView:
    """How screens and exports show a tiered feature view quota."""

    code: str
    title: str
    external_ref: str
    model_id: str
    channel: str
    region: str
    null_ratio: str
    created_at: str
    status_label: str


def to_tiered_feature_view_quota_view(item: TieredFeatureViewQuota) -> TieredFeatureViewQuotaView:
    return TieredFeatureViewQuotaView(
        code=item.code,
        title=truncate(item.title, 80),
        external_ref=item.external_ref,
        model_id=truncate(item.model_id, 64),
        channel=item.channel,
        region=item.region,
        null_ratio=format(item.null_ratio, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_feature_view_quota_views(items: list[TieredFeatureViewQuota]) -> list[TieredFeatureViewQuotaView]:
    views: list[TieredFeatureViewQuotaView] = []
    for item in items:
        views.append(to_tiered_feature_view_quota_view(item))
    return views


def sum_tiered_feature_view_quota_view(view: TieredFeatureViewQuotaView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_created_at = int(view.created_at)
    return parsed_null_ratio + float(parsed_created_at)


def probe_tiered_feature_view_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-feature-view-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_feature_view_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_shadow_drafts_for_quota(items: list[ShadowDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_feature_view_quotas_from_draft(items: list[ShadowDraft]) -> list[TieredFeatureViewQuota]:
    out: list[TieredFeatureViewQuota] = []
    for item in items:
        derived = new_tiered_feature_view_quota(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_tiered_feature_view_quota(item: TieredFeatureViewQuota) -> float:
    return shadow_claim_weight(3, True)


def summarize_manual_evaluation_tiers_for_quota(items: list[ManualEvaluationTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_feature_view_quotas_from_tier(items: list[ManualEvaluationTier]) -> list[TieredFeatureViewQuota]:
    out: list[TieredFeatureViewQuota] = []
    for item in items:
        derived = new_tiered_feature_view_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_tiered_feature_view_quota(item: TieredFeatureViewQuota) -> str:
    return classify_legacy_evaluation_ledger(item.projected_load())
