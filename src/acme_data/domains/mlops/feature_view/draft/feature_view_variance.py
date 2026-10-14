"""Feature view variances: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class FeatureViewVarianceStatus(StrEnum):
    """Where a feature view variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewVariance:
    """The record of a feature view variance and its current status."""

    code: str
    label: str
    contact_email: str
    tags: list[str]
    schema_version: int
    summary: str
    feature_name: str
    dataset_id: str
    checksum: str
    ratio: float
    status: FeatureViewVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewVarianceStatus) -> bool:
        match self.status:
            case FeatureViewVarianceStatus.REQUESTED:
                match next_:
                    case FeatureViewVarianceStatus.REVOKED | FeatureViewVarianceStatus.EXPIRED:
                        return True
                return False
            case FeatureViewVarianceStatus.GRANTED:
                match next_:
                    case FeatureViewVarianceStatus.REVOKED | FeatureViewVarianceStatus.EXPIRED:
                        return True
                return False
            case FeatureViewVarianceStatus.REVOKED:
                match next_:
                    case FeatureViewVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.ratio - float(self.schema_version), 2)

    def copy(self) -> FeatureViewVariance:
        return FeatureViewVariance(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            tags=self.tags,
            schema_version=self.schema_version,
            summary=self.summary,
            feature_name=self.feature_name,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_variance(code: str, label: str) -> FeatureViewVariance:
    """Starts a feature view variance in status requested."""
    return FeatureViewVariance(
        code=code,
        label=label,
        contact_email="",
        tags=[],
        schema_version=0,
        summary="",
        feature_name="",
        dataset_id="",
        checksum="",
        ratio=0.0,
        status=FeatureViewVarianceStatus.REQUESTED,
    )


class FeatureViewVarianceRule(Protocol):
    """A rule a feature view variance must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewVariance) -> list[str]: ...


@dataclass
class FeatureViewVarianceRequiredSummaryRule:
    message: str

    def check(self, item: FeatureViewVariance) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewVarianceRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewVarianceCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewVarianceAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: FeatureViewVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is expired"]
        return []


@dataclass
class FeatureViewVarianceRequiredLabelRule:
    message: str

    def check(self, item: FeatureViewVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewVarianceContactEmailLengthRule:
    max_length: int

    def check(self, item: FeatureViewVariance) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewVarianceValidator:
    """Runs every rule of a feature view variance."""

    rules: list[FeatureViewVarianceRule]

    def validate(self, item: FeatureViewVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_variance_validator() -> FeatureViewVarianceValidator:
    return FeatureViewVarianceValidator(
        rules=[FeatureViewVarianceRequiredSummaryRule(message="feature view variance needs this field"), FeatureViewVarianceRequiredCodeRule(message="feature view variance needs this field"), FeatureViewVarianceCodeLengthRule(max_length=255), FeatureViewVarianceAllowedFeatureNameRule(allowed=["rolling"]), FeatureViewVarianceRequiredLabelRule(message="feature view variance needs an entry"), FeatureViewVarianceContactEmailLengthRule(max_length=32)],
    )


class FeatureViewVarianceStore(Protocol):
    """Keeps feature view variances by code."""

    def find(self, code: str) -> FeatureViewVariance | None: ...

    def save(self, item: FeatureViewVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewVariance]: ...


@dataclass
class MemoryFeatureViewVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewVariance]
    order: list[str]

    def find(self, code: str) -> FeatureViewVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewVariance) -> None:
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

    def list(self) -> list[FeatureViewVariance]:
        out: list[FeatureViewVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_variance_store() -> FeatureViewVarianceStore:
    return MemoryFeatureViewVarianceStore(items={}, order=[])


@dataclass
class CachedFeatureViewVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewVarianceStore
    entries: dict[str, FeatureViewVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewVariance]:
        return self.inner.list()


def new_cached_feature_view_variance_store(
    inner: MemoryFeatureViewVarianceStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewVarianceStore:
    return CachedFeatureViewVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewVarianceQuery:
    """Selects feature view variances. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewVariance]) -> list[FeatureViewVariance]:
        matched: list[FeatureViewVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_variances(
    store: FeatureViewVarianceStore,
    query: FeatureViewVarianceQuery,
) -> list[FeatureViewVariance]:
    return query.apply(store.list())


@dataclass
class FeatureViewVarianceView:
    """How screens and exports show a feature view variance."""

    code: str
    label: str
    contact_email: str
    schema_version: str
    summary: str
    feature_name: str
    dataset_id_text: str
    checksum: str
    ratio: str
    status_label: str


def to_feature_view_variance_view(item: FeatureViewVariance) -> FeatureViewVarianceView:
    return FeatureViewVarianceView(
        code=item.code,
        label=item.label,
        contact_email=truncate(item.contact_email, 64),
        schema_version=str(item.schema_version),
        summary=item.summary,
        feature_name=item.feature_name,
        dataset_id_text=item.dataset_id,
        checksum=item.checksum,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_variance_views(items: list[FeatureViewVariance]) -> list[FeatureViewVarianceView]:
    views: list[FeatureViewVarianceView] = []
    for item in items:
        views.append(to_feature_view_variance_view(item))
    return views


def sum_feature_view_variance_view(view: FeatureViewVarianceView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_ratio = float(view.ratio)
    return float(parsed_schema_version) + parsed_ratio


@dataclass
class FeatureViewVarianceDesk:
    """Moves feature view variances through their life cycle and keeps a journal of what it did."""

    store: FeatureViewVarianceStore
    validator: FeatureViewVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewVarianceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewVarianceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_feature_view_variance_desk(store: FeatureViewVarianceStore, clock: Clock) -> FeatureViewVarianceDesk:
    return FeatureViewVarianceDesk(
        store=store,
        validator=default_feature_view_variance_validator(),
        clock=clock,
        journal=[],
    )


def feature_view_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43936.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43936.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_feature_view_variance_code(code: str) -> str:
    """Puts a feature view variance code in its canonical FVV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVV-"):
        return clean
    return f"FVV-{clean.replace(' ', '-')}"


def feature_view_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_feature_view_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
