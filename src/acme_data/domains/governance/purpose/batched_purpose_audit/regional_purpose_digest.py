"""Regional purpose digests: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.policy.legacy_purpose_profile import LegacyPurposeProfile
from acme_data.domains.governance.purpose.policy.tiered_purpose_review import classify_tiered_purpose_review
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RegionalPurposeDigestStatus(StrEnum):
    """Where a regional purpose digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalPurposeDigest:
    """The record of a regional purpose digest and its current status."""

    code: str
    label: str
    revision: int
    retries: int
    updated_at: int
    dataset_id: str
    model_id: str
    sequence: int
    ratio: float
    name: str
    status: RegionalPurposeDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPurposeDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalPurposeDigestStatus) -> bool:
        match self.status:
            case RegionalPurposeDigestStatus.REQUESTED:
                return next_ == RegionalPurposeDigestStatus.EXPIRED
            case RegionalPurposeDigestStatus.GRANTED:
                match next_:
                    case RegionalPurposeDigestStatus.REVOKED | RegionalPurposeDigestStatus.EXPIRED:
                        return True
                return False
            case RegionalPurposeDigestStatus.REVOKED:
                match next_:
                    case RegionalPurposeDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalPurposeDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional purpose digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(float(self.revision) + float(self.updated_at), 2)

    def copy(self) -> RegionalPurposeDigest:
        return RegionalPurposeDigest(
            code=self.code,
            label=self.label,
            revision=self.revision,
            retries=self.retries,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            model_id=self.model_id,
            sequence=self.sequence,
            ratio=self.ratio,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_purpose_digest(code: str, label: str) -> RegionalPurposeDigest:
    """Starts a regional purpose digest in status requested."""
    return RegionalPurposeDigest(
        code=code,
        label=label,
        revision=0,
        retries=0,
        updated_at=0,
        dataset_id="",
        model_id="",
        sequence=0,
        ratio=0.0,
        name="",
        status=RegionalPurposeDigestStatus.REQUESTED,
    )


class RegionalPurposeDigestRule(Protocol):
    """A rule a regional purpose digest must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPurposeDigest) -> list[str]: ...


@dataclass
class RegionalPurposeDigestModelIdLengthRule:
    max_length: int

    def check(self, item: RegionalPurposeDigest) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalPurposeDigestSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RegionalPurposeDigest) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalPurposeDigestRequiredModelIdRule:
    message: str

    def check(self, item: RegionalPurposeDigest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPurposeDigestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalPurposeDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalPurposeDigestValidator:
    """Runs every rule of a regional purpose digest."""

    rules: list[RegionalPurposeDigestRule]

    def validate(self, item: RegionalPurposeDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalPurposeDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPurposeDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_purpose_digest_validator() -> RegionalPurposeDigestValidator:
    return RegionalPurposeDigestValidator(
        rules=[RegionalPurposeDigestModelIdLengthRule(max_length=255), RegionalPurposeDigestSequenceRangeRule(min=120, max=3600), RegionalPurposeDigestRequiredModelIdRule(message="regional purpose digest needs this field"), RegionalPurposeDigestCodePrefixRule(prefix="ACM")],
    )


class RegionalPurposeDigestStore(Protocol):
    """Keeps regional purpose digests by code."""

    def find(self, code: str) -> RegionalPurposeDigest | None: ...

    def save(self, item: RegionalPurposeDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalPurposeDigest]: ...


@dataclass
class MemoryRegionalPurposeDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalPurposeDigest]
    order: list[str]

    def find(self, code: str) -> RegionalPurposeDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalPurposeDigest) -> None:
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

    def list(self) -> list[RegionalPurposeDigest]:
        out: list[RegionalPurposeDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_purpose_digest_store() -> RegionalPurposeDigestStore:
    return MemoryRegionalPurposeDigestStore(items={}, order=[])


@dataclass
class CachedRegionalPurposeDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalPurposeDigestStore
    entries: dict[str, RegionalPurposeDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalPurposeDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalPurposeDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalPurposeDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalPurposeDigest]:
        return self.inner.list()


def new_cached_regional_purpose_digest_store(
    inner: MemoryRegionalPurposeDigestStore,
    ttl: int,
    clock: Clock,
) -> RegionalPurposeDigestStore:
    return CachedRegionalPurposeDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalPurposeDigestQuery:
    """Selects regional purpose digests. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalPurposeDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalPurposeDigest]) -> list[RegionalPurposeDigest]:
        matched: list[RegionalPurposeDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_purpose_digests(
    store: RegionalPurposeDigestStore,
    query: RegionalPurposeDigestQuery,
) -> list[RegionalPurposeDigest]:
    return query.apply(store.list())


class RegionalPurposeDigestAdjuster(Protocol):
    """One step of the regional purpose digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalPurposeDigest, value: float) -> float: ...


@dataclass
class CapRegionalPurposeDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalPurposeDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalPurposeDigestUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RegionalPurposeDigest, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredRegionalPurposeDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalPurposeDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalPurposeDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalPurposeDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalPurposeDigestEngine:
    """Runs the regional purpose digest steps in order and keeps a trace of each."""

    steps: list[RegionalPurposeDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalPurposeDigest) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalPurposeDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_purpose_digest_engine() -> RegionalPurposeDigestEngine:
    return RegionalPurposeDigestEngine(
        steps=[CapRegionalPurposeDigestAdjuster(cap=41981.0), RegionalPurposeDigestUpdatedAtOffsetAdjuster(weight=1.21), TieredRegionalPurposeDigestAdjuster(bounds=[2839.0, 3706.0, 8271.0, 8387.0], rates=[0.89, 1.13, 0.88, 1.17]), RoundingRegionalPurposeDigestAdjuster(step=0.25)],
        trace=[],
        floor=2.8,
        ceiling=8541.7,
    )


@dataclass
class RegionalPurposeDigestView:
    """How screens and exports show a regional purpose digest."""

    code: str
    label_text: str
    revision: str
    retries_text: str
    updated_at: str
    dataset_id: str
    model_id_text: str
    sequence: str
    ratio_text: str
    name_text: str
    status_label: str


def to_regional_purpose_digest_view(item: RegionalPurposeDigest) -> RegionalPurposeDigestView:
    return RegionalPurposeDigestView(
        code=item.code,
        label_text=item.label,
        revision=str(item.revision),
        retries_text=str(item.retries),
        updated_at=str(item.updated_at),
        dataset_id=truncate(item.dataset_id, 80),
        model_id_text=item.model_id,
        sequence=str(item.sequence),
        ratio_text=format(item.ratio, ".2f"),
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_regional_purpose_digest_views(items: list[RegionalPurposeDigest]) -> list[RegionalPurposeDigestView]:
    views: list[RegionalPurposeDigestView] = []
    for item in items:
        views.append(to_regional_purpose_digest_view(item))
    return views


def sum_regional_purpose_digest_view(view: RegionalPurposeDigestView) -> float:
    parsed_revision = int(view.revision)
    parsed_retries = int(view.retries_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_revision) + float(parsed_retries) + float(parsed_updated_at)


def regional_purpose_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_purpose_digest_code(code: str) -> str:
    """Puts a regional purpose digest code in its canonical RPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPD-"):
        return clean
    return f"RPD-{clean.replace(' ', '-')}"


def regional_purpose_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_legacy_purpose_profiles_for_digest(items: list[LegacyPurposeProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_regional_purpose_digests_from_profile(items: list[LegacyPurposeProfile]) -> list[RegionalPurposeDigest]:
    out: list[RegionalPurposeDigest] = []
    for item in items:
        derived = new_regional_purpose_digest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_regional_purpose_digest(item: RegionalPurposeDigest) -> str:
    return classify_tiered_purpose_review(item.net_total())
