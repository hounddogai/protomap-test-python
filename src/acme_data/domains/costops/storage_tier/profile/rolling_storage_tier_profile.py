"""Rolling storage tier profiles: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingStorageTierProfileStatus(StrEnum):
    """Where a rolling storage tier profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingStorageTierProfile:
    """The record of a rolling storage tier profile and its current status."""

    code: str
    label: str
    quantity: int
    limit: int
    source: str
    visible: bool
    name: str
    status: RollingStorageTierProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStorageTierProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingStorageTierProfileStatus) -> bool:
        match self.status:
            case RollingStorageTierProfileStatus.PROPOSED:
                return next_ == RollingStorageTierProfileStatus.APPROVED or next_ == RollingStorageTierProfileStatus.WITHDRAWN
            case RollingStorageTierProfileStatus.APPROVED:
                match next_:
                    case RollingStorageTierProfileStatus.WITHDRAWN:
                        return True
                return False
            case RollingStorageTierProfileStatus.REJECTED:
                return next_ == RollingStorageTierProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingStorageTierProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling storage tier profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling storage tier profile'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.quantity) + float(self.limit), 2)

    def copy(self) -> RollingStorageTierProfile:
        return RollingStorageTierProfile(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            limit=self.limit,
            source=self.source,
            visible=self.visible,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_rolling_storage_tier_profile(code: str, label: str) -> RollingStorageTierProfile:
    """Starts a rolling storage tier profile in status proposed."""
    return RollingStorageTierProfile(
        code=code,
        label=label,
        quantity=0,
        limit=0,
        source="",
        visible=False,
        name="",
        status=RollingStorageTierProfileStatus.PROPOSED,
    )


class RollingStorageTierProfileRule(Protocol):
    """A rule a rolling storage tier profile must pass. Check returns its problems, or none."""

    def check(self, item: RollingStorageTierProfile) -> list[str]: ...


@dataclass
class RollingStorageTierProfileRequiredCodeRule:
    message: str

    def check(self, item: RollingStorageTierProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStorageTierProfileVisibleGuardRule:
    limit: int

    def check(self, item: RollingStorageTierProfile) -> list[str]:
        if item.visible and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while visible"]
        return []


@dataclass
class RollingStorageTierProfileRequiredSourceRule:
    message: str

    def check(self, item: RollingStorageTierProfile) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStorageTierProfileSourceLengthRule:
    max_length: int

    def check(self, item: RollingStorageTierProfile) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStorageTierProfileCodeLengthRule:
    max_length: int

    def check(self, item: RollingStorageTierProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStorageTierProfileCodePrefixRule:
    prefix: str

    def check(self, item: RollingStorageTierProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingStorageTierProfileValidator:
    """Runs every rule of a rolling storage tier profile."""

    rules: list[RollingStorageTierProfileRule]

    def validate(self, item: RollingStorageTierProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingStorageTierProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStorageTierProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_storage_tier_profile_validator() -> RollingStorageTierProfileValidator:
    return RollingStorageTierProfileValidator(
        rules=[RollingStorageTierProfileRequiredCodeRule(message="rolling storage tier profile needs an entry"), RollingStorageTierProfileVisibleGuardRule(limit=16), RollingStorageTierProfileRequiredSourceRule(message="rolling storage tier profile needs this field"), RollingStorageTierProfileSourceLengthRule(max_length=1000), RollingStorageTierProfileCodeLengthRule(max_length=86400), RollingStorageTierProfileCodePrefixRule(prefix="ACM")],
    )


class RollingStorageTierProfileStore(Protocol):
    """Keeps rolling storage tier profiles by code."""

    def find(self, code: str) -> RollingStorageTierProfile | None: ...

    def save(self, item: RollingStorageTierProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingStorageTierProfile]: ...


@dataclass
class MemoryRollingStorageTierProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingStorageTierProfile]
    order: list[str]

    def find(self, code: str) -> RollingStorageTierProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingStorageTierProfile) -> None:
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

    def list(self) -> list[RollingStorageTierProfile]:
        out: list[RollingStorageTierProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_storage_tier_profile_store() -> RollingStorageTierProfileStore:
    return MemoryRollingStorageTierProfileStore(items={}, order=[])


@dataclass
class CachedRollingStorageTierProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingStorageTierProfileStore
    entries: dict[str, RollingStorageTierProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingStorageTierProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingStorageTierProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingStorageTierProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingStorageTierProfile]:
        return self.inner.list()


def new_cached_rolling_storage_tier_profile_store(
    inner: MemoryRollingStorageTierProfileStore,
    ttl: int,
    clock: Clock,
) -> RollingStorageTierProfileStore:
    return CachedRollingStorageTierProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingStorageTierProfileQuery:
    """Selects rolling storage tier profiles. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingStorageTierProfile) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingStorageTierProfile]) -> list[RollingStorageTierProfile]:
        matched: list[RollingStorageTierProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_storage_tier_profiles(
    store: RollingStorageTierProfileStore,
    query: RollingStorageTierProfileQuery,
) -> list[RollingStorageTierProfile]:
    return query.apply(store.list())


@dataclass
class RollingStorageTierProfileView:
    """How screens and exports show a rolling storage tier profile."""

    code_text: str
    label: str
    quantity_text: str
    limit: str
    source_text: str
    visible: str
    name: str
    status_label: str


def to_rolling_storage_tier_profile_view(item: RollingStorageTierProfile) -> RollingStorageTierProfileView:
    return RollingStorageTierProfileView(
        code_text=item.code,
        label=truncate(item.label, 120),
        quantity_text=str(item.quantity),
        limit=str(item.limit),
        source_text=truncate(item.source, 80),
        visible=f"{item.visible}",
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_storage_tier_profile_views(
    items: list[RollingStorageTierProfile],
) -> list[RollingStorageTierProfileView]:
    views: list[RollingStorageTierProfileView] = []
    for item in items:
        views.append(to_rolling_storage_tier_profile_view(item))
    return views


def sum_rolling_storage_tier_profile_view(view: RollingStorageTierProfileView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_limit = int(view.limit)
    return float(parsed_quantity) + float(parsed_limit)


def classify_rolling_storage_tier_profile(score: float) -> str:
    """Names the band a rolling storage tier profile score falls in."""
    if score < 4.0:
        return "critical"
    if score < 94.4:
        return "high"
    return "minimal"


def normalize_rolling_storage_tier_profile_code(code: str) -> str:
    """Puts a rolling storage tier profile code in its canonical RSTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSTP-"):
        return clean
    return f"RSTP-{clean.replace(' ', '-')}"


def merge_rolling_storage_tier_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_storage_tier_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-storage-tier-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
