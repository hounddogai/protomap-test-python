"""Default throttle policies: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.draft.connector_entry import normalize_connector_entry_code
from acme_data.domains.ingestion.connector.draft.connector_record import ConnectorRecord
from acme_data.domains.ingestion.throttle.claim.rolling_throttle_bundle import RollingThrottleBundle
from acme_data.domains.ingestion.throttle.claim.throttle_claim import normalize_throttle_claim_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultThrottlePolicyStatus(StrEnum):
    """Where a default throttle policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultThrottlePolicy:
    """A default throttle policy as the throttle team keeps it."""

    code: str
    title: str
    feature_name: str
    external_ref: str
    archived: bool
    row_count: int
    notes: str
    attributes: dict[str, str]
    source: str
    status: DefaultThrottlePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottlePolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottlePolicyStatus) -> bool:
        match self.status:
            case DefaultThrottlePolicyStatus.PROPOSED:
                match next_:
                    case DefaultThrottlePolicyStatus.APPROVED | DefaultThrottlePolicyStatus.WITHDRAWN:
                        return True
                return False
            case DefaultThrottlePolicyStatus.APPROVED:
                return next_ == DefaultThrottlePolicyStatus.REJECTED or next_ == DefaultThrottlePolicyStatus.WITHDRAWN
            case DefaultThrottlePolicyStatus.REJECTED:
                match next_:
                    case DefaultThrottlePolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultThrottlePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> DefaultThrottlePolicy:
        return DefaultThrottlePolicy(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            external_ref=self.external_ref,
            archived=self.archived,
            row_count=self.row_count,
            notes=self.notes,
            attributes=self.attributes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_throttle_policy(code: str, title: str) -> DefaultThrottlePolicy:
    """Starts a default throttle policy in status proposed."""
    return DefaultThrottlePolicy(
        code=code,
        title=title,
        feature_name="",
        external_ref="",
        archived=False,
        row_count=0,
        notes="",
        attributes={},
        source="",
        status=DefaultThrottlePolicyStatus.PROPOSED,
    )


class DefaultThrottlePolicyRule(Protocol):
    """A rule a default throttle policy must pass. Check returns its problems, or none."""

    def check(self, item: DefaultThrottlePolicy) -> list[str]: ...


@dataclass
class DefaultThrottlePolicyRequiredExternalRefRule:
    message: str

    def check(self, item: DefaultThrottlePolicy) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottlePolicyTitleLengthRule:
    max_length: int

    def check(self, item: DefaultThrottlePolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottlePolicyCodeLengthRule:
    max_length: int

    def check(self, item: DefaultThrottlePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottlePolicyRequiredTitleRule:
    message: str

    def check(self, item: DefaultThrottlePolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottlePolicyFeatureNameLengthRule:
    max_length: int

    def check(self, item: DefaultThrottlePolicy) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottlePolicyCodePrefixRule:
    prefix: str

    def check(self, item: DefaultThrottlePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultThrottlePolicyValidator:
    """Runs every rule of a default throttle policy."""

    rules: list[DefaultThrottlePolicyRule]

    def validate(self, item: DefaultThrottlePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultThrottlePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultThrottlePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_throttle_policy_validator() -> DefaultThrottlePolicyValidator:
    return DefaultThrottlePolicyValidator(
        rules=[DefaultThrottlePolicyRequiredExternalRefRule(message="default throttle policy needs a value"), DefaultThrottlePolicyTitleLengthRule(max_length=1000), DefaultThrottlePolicyCodeLengthRule(max_length=1000), DefaultThrottlePolicyRequiredTitleRule(message="default throttle policy needs this field"), DefaultThrottlePolicyFeatureNameLengthRule(max_length=1000), DefaultThrottlePolicyCodePrefixRule(prefix="Q")],
    )


class DefaultThrottlePolicyStore(Protocol):
    """Keeps default throttle policies by code."""

    def find(self, code: str) -> DefaultThrottlePolicy | None: ...

    def save(self, item: DefaultThrottlePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultThrottlePolicy]: ...


@dataclass
class MemoryDefaultThrottlePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultThrottlePolicy]
    order: list[str]

    def find(self, code: str) -> DefaultThrottlePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultThrottlePolicy) -> None:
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

    def list(self) -> list[DefaultThrottlePolicy]:
        out: list[DefaultThrottlePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_throttle_policy_store() -> DefaultThrottlePolicyStore:
    return MemoryDefaultThrottlePolicyStore(items={}, order=[])


@dataclass
class CachedDefaultThrottlePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultThrottlePolicyStore
    entries: dict[str, DefaultThrottlePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultThrottlePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultThrottlePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultThrottlePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultThrottlePolicy]:
        return self.inner.list()


def new_cached_default_throttle_policy_store(
    inner: MemoryDefaultThrottlePolicyStore,
    ttl: int,
    clock: Clock,
) -> DefaultThrottlePolicyStore:
    return CachedDefaultThrottlePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultThrottlePolicyQuery:
    """Selects default throttle policies. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultThrottlePolicy) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultThrottlePolicy]) -> list[DefaultThrottlePolicy]:
        matched: list[DefaultThrottlePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_throttle_policies(
    store: DefaultThrottlePolicyStore,
    query: DefaultThrottlePolicyQuery,
) -> list[DefaultThrottlePolicy]:
    return query.apply(store.list())


@dataclass
class DefaultThrottlePolicyReport:
    """Totals of default throttle policies by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_throttle_policy_report(
    title: str,
    items: list[DefaultThrottlePolicy],
    clock: Clock,
) -> DefaultThrottlePolicyReport:
    groups: dict[str, list[DefaultThrottlePolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultThrottlePolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultThrottlePolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultThrottlePolicyDesk:
    """Moves default throttle policies through their life cycle and keeps a journal of what it did."""

    store: DefaultThrottlePolicyStore
    validator: DefaultThrottlePolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultThrottlePolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default throttle policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultThrottlePolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_default_throttle_policy_desk(store: DefaultThrottlePolicyStore, clock: Clock) -> DefaultThrottlePolicyDesk:
    return DefaultThrottlePolicyDesk(
        store=store,
        validator=default_default_throttle_policy_validator(),
        clock=clock,
        journal=[],
    )


def default_throttle_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47970.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47970.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_throttle_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def default_throttle_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_rolling_throttle_bundles_for_policy(items: list[RollingThrottleBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_default_throttle_policies_from_bundle(items: list[RollingThrottleBundle]) -> list[DefaultThrottlePolicy]:
    out: list[DefaultThrottlePolicy] = []
    for item in items:
        derived = new_default_throttle_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_default_throttle_policy(item: DefaultThrottlePolicy) -> str:
    return normalize_throttle_claim_code(item.code)


def summarize_connector_records_for_policy(items: list[ConnectorRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_default_throttle_policies_from_record(items: list[ConnectorRecord]) -> list[DefaultThrottlePolicy]:
    out: list[DefaultThrottlePolicy] = []
    for item in items:
        derived = new_default_throttle_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_default_throttle_policy(item: DefaultThrottlePolicy) -> str:
    return normalize_connector_entry_code(item.code)
