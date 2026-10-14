"""Parameter notices: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterNoticeStatus(StrEnum):
    """Where a parameter notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ParameterNotice:
    """A parameter notice. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    expires_at: int
    budget: float
    amount: float
    row_count: int
    external_ref: str
    tags: list[str]
    feature_name: str
    ends_at: int
    status: ParameterNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterNoticeStatus) -> bool:
        match self.status:
            case ParameterNoticeStatus.CREATED:
                match next_:
                    case ParameterNoticeStatus.VALIDATED | ParameterNoticeStatus.PUBLISHED:
                        return True
                return False
            case ParameterNoticeStatus.VALIDATED:
                return next_ == ParameterNoticeStatus.PUBLISHED or next_ == ParameterNoticeStatus.RETIRED
            case ParameterNoticeStatus.PUBLISHED:
                return next_ == ParameterNoticeStatus.RETIRED
        return False

    def move_to(self, next_: ParameterNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.expires_at) + float(self.ends_at), 2)

    def copy(self) -> ParameterNotice:
        return ParameterNotice(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            expires_at=self.expires_at,
            budget=self.budget,
            amount=self.amount,
            row_count=self.row_count,
            external_ref=self.external_ref,
            tags=self.tags,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_parameter_notice(code: str, label: str) -> ParameterNotice:
    """Starts a parameter notice in status created."""
    return ParameterNotice(
        code=code,
        label=label,
        schema_version=0,
        expires_at=0,
        budget=0.0,
        amount=0.0,
        row_count=0,
        external_ref="",
        tags=[],
        feature_name="",
        ends_at=0,
        status=ParameterNoticeStatus.CREATED,
    )


class ParameterNoticeRule(Protocol):
    """A rule a parameter notice must pass. Check returns its problems, or none."""

    def check(self, item: ParameterNotice) -> list[str]: ...


@dataclass
class ParameterNoticeCodeLengthRule:
    max_length: int

    def check(self, item: ParameterNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ParameterNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterNoticeAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ParameterNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class ParameterNoticeFeatureNameLengthRule:
    max_length: int

    def check(self, item: ParameterNotice) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterNoticeBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ParameterNotice) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ParameterNoticeRequiredFeatureNameRule:
    message: str

    def check(self, item: ParameterNotice) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterNoticeValidator:
    """Runs every rule of a parameter notice."""

    rules: list[ParameterNoticeRule]

    def validate(self, item: ParameterNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_notice_validator() -> ParameterNoticeValidator:
    return ParameterNoticeValidator(
        rules=[ParameterNoticeCodeLengthRule(max_length=80), ParameterNoticeCodePrefixRule(prefix="REF"), ParameterNoticeAllowedLabelRule(allowed=[]), ParameterNoticeFeatureNameLengthRule(max_length=3600), ParameterNoticeBudgetRangeRule(min=3.0, max=865.6), ParameterNoticeRequiredFeatureNameRule(message="parameter notice needs an entry")],
    )


class ParameterNoticeStore(Protocol):
    """Keeps parameter notices by code."""

    def find(self, code: str) -> ParameterNotice | None: ...

    def save(self, item: ParameterNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterNotice]: ...


@dataclass
class MemoryParameterNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterNotice]
    order: list[str]

    def find(self, code: str) -> ParameterNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterNotice) -> None:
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

    def list(self) -> list[ParameterNotice]:
        out: list[ParameterNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_notice_store() -> ParameterNoticeStore:
    return MemoryParameterNoticeStore(items={}, order=[])


@dataclass
class CachedParameterNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterNoticeStore
    entries: dict[str, ParameterNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterNotice]:
        return self.inner.list()


def new_cached_parameter_notice_store(
    inner: MemoryParameterNoticeStore,
    ttl: int,
    clock: Clock,
) -> ParameterNoticeStore:
    return CachedParameterNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterNoticeQuery:
    """Selects parameter notices. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterNotice]) -> list[ParameterNotice]:
        matched: list[ParameterNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_notices(store: ParameterNoticeStore, query: ParameterNoticeQuery) -> list[ParameterNotice]:
    return query.apply(store.list())


@dataclass
class ParameterNoticeView:
    """How screens and exports show a parameter notice."""

    code: str
    label_text: str
    schema_version: str
    expires_at: str
    budget_text: str
    amount: str
    row_count_text: str
    external_ref: str
    feature_name: str
    ends_at: str
    status_label: str


def to_parameter_notice_view(item: ParameterNotice) -> ParameterNoticeView:
    return ParameterNoticeView(
        code=item.code,
        label_text=truncate(item.label, 80),
        schema_version=str(item.schema_version),
        expires_at=str(item.expires_at),
        budget_text=format(item.budget, ".2f"),
        amount=format(item.amount, ".2f"),
        row_count_text=str(item.row_count),
        external_ref=truncate(item.external_ref, 120),
        feature_name=item.feature_name,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_notice_views(items: list[ParameterNotice]) -> list[ParameterNoticeView]:
    views: list[ParameterNoticeView] = []
    for item in items:
        views.append(to_parameter_notice_view(item))
    return views


def sum_parameter_notice_view(view: ParameterNoticeView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_expires_at = int(view.expires_at)
    parsed_budget = float(view.budget_text)
    return float(parsed_schema_version) + float(parsed_expires_at) + parsed_budget


@dataclass
class ParameterNoticeReport:
    """Totals of parameter notices by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_parameter_notice_report(title: str, items: list[ParameterNotice], clock: Clock) -> ParameterNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ParameterNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterNoticeManager:
    """Moves parameter notices through their life cycle and keeps a journal of what it did."""

    store: ParameterNoticeStore
    validator: ParameterNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_parameter_notice_manager(store: ParameterNoticeStore, clock: Clock) -> ParameterNoticeManager:
    return ParameterNoticeManager(
        store=store,
        validator=default_parameter_notice_validator(),
        clock=clock,
        journal=[],
    )


def probe_parameter_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def parameter_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def parameter_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
