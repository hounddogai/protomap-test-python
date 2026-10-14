"""Chargeback targets: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ChargebackTargetStatus(StrEnum):
    """Where a chargeback target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackTarget:
    """A chargeback target as the chargeback team keeps it."""

    code: str
    label: str
    sequence: int
    feature_name: str
    weight: float
    null_ratio: float
    attributes: dict[str, str]
    status: ChargebackTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackTargetStatus) -> bool:
        match self.status:
            case ChargebackTargetStatus.REQUESTED:
                match next_:
                    case ChargebackTargetStatus.REVOKED:
                        return True
                return False
            case ChargebackTargetStatus.GRANTED:
                return next_ == ChargebackTargetStatus.REVOKED
            case ChargebackTargetStatus.REVOKED:
                match next_:
                    case ChargebackTargetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'chargeback target'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.weight * self.null_ratio, 2)

    def copy(self) -> ChargebackTarget:
        return ChargebackTarget(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            feature_name=self.feature_name,
            weight=self.weight,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_target(code: str, label: str) -> ChargebackTarget:
    """Starts a chargeback target in status requested."""
    return ChargebackTarget(
        code=code,
        label=label,
        sequence=0,
        feature_name="",
        weight=0.0,
        null_ratio=0.0,
        attributes={},
        status=ChargebackTargetStatus.REQUESTED,
    )


class ChargebackTargetRule(Protocol):
    """A rule a chargeback target must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackTarget) -> list[str]: ...


@dataclass
class ChargebackTargetNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackTarget) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ChargebackTargetCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackTargetRequiredCodeRule:
    message: str

    def check(self, item: ChargebackTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ChargebackTargetValidator:
    """Runs every rule of a chargeback target."""

    rules: list[ChargebackTargetRule]

    def validate(self, item: ChargebackTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_target_validator() -> ChargebackTargetValidator:
    return ChargebackTargetValidator(
        rules=[ChargebackTargetNullRatioRangeRule(min=7.4, max=1670.7), ChargebackTargetCodePrefixRule(prefix="REF"), ChargebackTargetRequiredCodeRule(message="chargeback target needs a value"), ChargebackTargetAllowedCodeRule(allowed=[])],
    )


class ChargebackTargetStore(Protocol):
    """Keeps chargeback targets by code."""

    def find(self, code: str) -> ChargebackTarget | None: ...

    def save(self, item: ChargebackTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackTarget]: ...


@dataclass
class MemoryChargebackTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackTarget]
    order: list[str]

    def find(self, code: str) -> ChargebackTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackTarget) -> None:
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

    def list(self) -> list[ChargebackTarget]:
        out: list[ChargebackTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_target_store() -> ChargebackTargetStore:
    return MemoryChargebackTargetStore(items={}, order=[])


@dataclass
class CachedChargebackTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackTargetStore
    entries: dict[str, ChargebackTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackTarget]:
        return self.inner.list()


def new_cached_chargeback_target_store(
    inner: MemoryChargebackTargetStore,
    ttl: int,
    clock: Clock,
) -> ChargebackTargetStore:
    return CachedChargebackTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackTargetQuery:
    """Selects chargeback targets. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackTarget]) -> list[ChargebackTarget]:
        matched: list[ChargebackTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_targets(store: ChargebackTargetStore, query: ChargebackTargetQuery) -> list[ChargebackTarget]:
    return query.apply(store.list())


@dataclass
class ChargebackTargetView:
    """How screens and exports show a chargeback target."""

    code: str
    label: str
    sequence_text: str
    feature_name: str
    weight_text: str
    null_ratio: str
    status_label: str


def to_chargeback_target_view(item: ChargebackTarget) -> ChargebackTargetView:
    return ChargebackTargetView(
        code=item.code,
        label=item.label,
        sequence_text=str(item.sequence),
        feature_name=item.feature_name,
        weight_text=format(item.weight, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_target_views(items: list[ChargebackTarget]) -> list[ChargebackTargetView]:
    views: list[ChargebackTargetView] = []
    for item in items:
        views.append(to_chargeback_target_view(item))
    return views


def sum_chargeback_target_view(view: ChargebackTargetView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_weight = float(view.weight_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_sequence) + parsed_weight + parsed_null_ratio


def classify_chargeback_target(score: float) -> str:
    """Names the band a chargeback target score falls in."""
    if score < 39.0:
        return "elevated"
    if score < 51.7:
        return "low"
    if score < 98.6:
        return "watch"
    return "medium"


def normalize_chargeback_target_code(code: str) -> str:
    """Puts a chargeback target code in its canonical CT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CT-"):
        return clean
    return f"CT-{clean.replace(' ', '-')}"
