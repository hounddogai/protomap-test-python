"""Manual expectation agreements: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.segment.primary_rule_set_manifest import PrimaryRuleSetManifest
from acme_data.domains.quality.rule_set.segment.weighted_rule_set_profile import classify_weighted_rule_set_profile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualExpectationAgreementStatus(StrEnum):
    """Where a manual expectation agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualExpectationAgreement:
    """A manual expectation agreement. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    quantity: int
    channel: str
    retries: int
    status: ManualExpectationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExpectationAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualExpectationAgreementStatus) -> bool:
        match self.status:
            case ManualExpectationAgreementStatus.REQUESTED:
                return next_ == ManualExpectationAgreementStatus.GRANTED or next_ == ManualExpectationAgreementStatus.EXPIRED
            case ManualExpectationAgreementStatus.GRANTED:
                match next_:
                    case ManualExpectationAgreementStatus.REVOKED | ManualExpectationAgreementStatus.EXPIRED:
                        return True
                return False
            case ManualExpectationAgreementStatus.REVOKED:
                match next_:
                    case ManualExpectationAgreementStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExpectationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual expectation agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual expectation agreement'} {self.code}"

    def projected_load(self) -> float:
        return round(self.drift + float(self.quantity), 2)

    def copy(self) -> ManualExpectationAgreement:
        return ManualExpectationAgreement(
            code=self.code,
            label=self.label,
            drift=self.drift,
            quantity=self.quantity,
            channel=self.channel,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_expectation_agreement(code: str, label: str) -> ManualExpectationAgreement:
    """Starts a manual expectation agreement in status requested."""
    return ManualExpectationAgreement(
        code=code,
        label=label,
        drift=0.0,
        quantity=0,
        channel="",
        retries=0,
        status=ManualExpectationAgreementStatus.REQUESTED,
    )


class ManualExpectationAgreementStore(Protocol):
    """Keeps manual expectation agreements by code."""

    def find(self, code: str) -> ManualExpectationAgreement | None: ...

    def save(self, item: ManualExpectationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExpectationAgreement]: ...


@dataclass
class MemoryManualExpectationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExpectationAgreement]
    order: list[str]

    def find(self, code: str) -> ManualExpectationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExpectationAgreement) -> None:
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

    def list(self) -> list[ManualExpectationAgreement]:
        out: list[ManualExpectationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_expectation_agreement_store() -> ManualExpectationAgreementStore:
    return MemoryManualExpectationAgreementStore(items={}, order=[])


@dataclass
class CachedManualExpectationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExpectationAgreementStore
    entries: dict[str, ManualExpectationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExpectationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExpectationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExpectationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExpectationAgreement]:
        return self.inner.list()


def new_cached_manual_expectation_agreement_store(
    inner: MemoryManualExpectationAgreementStore,
    ttl: int,
    clock: Clock,
) -> ManualExpectationAgreementStore:
    return CachedManualExpectationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExpectationAgreementQuery:
    """Selects manual expectation agreements. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExpectationAgreement) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExpectationAgreement]) -> list[ManualExpectationAgreement]:
        matched: list[ManualExpectationAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_expectation_agreements(
    store: ManualExpectationAgreementStore,
    query: ManualExpectationAgreementQuery,
) -> list[ManualExpectationAgreement]:
    return query.apply(store.list())


@dataclass
class ManualExpectationAgreementView:
    """How screens and exports show a manual expectation agreement."""

    code_text: str
    label: str
    drift: str
    quantity: str
    channel: str
    retries: str
    status_label: str


def to_manual_expectation_agreement_view(item: ManualExpectationAgreement) -> ManualExpectationAgreementView:
    return ManualExpectationAgreementView(
        code_text=truncate(item.code, 40),
        label=item.label,
        drift=format(item.drift, ".2f"),
        quantity=str(item.quantity),
        channel=item.channel,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_manual_expectation_agreement_views(
    items: list[ManualExpectationAgreement],
) -> list[ManualExpectationAgreementView]:
    views: list[ManualExpectationAgreementView] = []
    for item in items:
        views.append(to_manual_expectation_agreement_view(item))
    return views


def sum_manual_expectation_agreement_view(view: ManualExpectationAgreementView) -> float:
    parsed_drift = float(view.drift)
    parsed_quantity = int(view.quantity)
    parsed_retries = int(view.retries)
    return parsed_drift + float(parsed_quantity) + float(parsed_retries)


@dataclass
class ManualExpectationAgreementReport:
    """Totals of manual expectation agreements by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_manual_expectation_agreement_report(
    title: str,
    items: list[ManualExpectationAgreement],
    clock: Clock,
) -> ManualExpectationAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualExpectationAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_manual_expectation_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-expectation-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_expectation_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_primary_rule_set_manifests_for_agreement(items: list[PrimaryRuleSetManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_expectation_agreements_from_manifest(
    items: list[PrimaryRuleSetManifest],
) -> list[ManualExpectationAgreement]:
    out: list[ManualExpectationAgreement] = []
    for item in items:
        derived = new_manual_expectation_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_manual_expectation_agreement(item: ManualExpectationAgreement) -> str:
    return classify_weighted_rule_set_profile(item.projected_load())
