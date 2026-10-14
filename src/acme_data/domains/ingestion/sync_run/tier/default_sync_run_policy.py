"""Default sync run policies: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.rule.global_cursor_template import GlobalCursorTemplate
from acme_data.domains.ingestion.cursor.rule.pending_cursor_window import normalize_pending_cursor_window_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultSyncRunPolicyStatus(StrEnum):
    """Where a default sync run policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultSyncRunPolicy:
    """The record of a default sync run policy and its current status."""

    code: str
    label: str
    currency: str
    timezone: str
    discount: float
    amount: float
    batch_size: int
    name: str
    status: DefaultSyncRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSyncRunPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultSyncRunPolicyStatus) -> bool:
        match self.status:
            case DefaultSyncRunPolicyStatus.PROPOSED:
                match next_:
                    case DefaultSyncRunPolicyStatus.APPROVED | DefaultSyncRunPolicyStatus.REJECTED:
                        return True
                return False
            case DefaultSyncRunPolicyStatus.APPROVED:
                match next_:
                    case DefaultSyncRunPolicyStatus.REJECTED | DefaultSyncRunPolicyStatus.WITHDRAWN:
                        return True
                return False
            case DefaultSyncRunPolicyStatus.REJECTED:
                return next_ == DefaultSyncRunPolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultSyncRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default sync run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default sync run policy'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.batch_size) + self.discount, 2)

    def copy(self) -> DefaultSyncRunPolicy:
        return DefaultSyncRunPolicy(
            code=self.code,
            label=self.label,
            currency=self.currency,
            timezone=self.timezone,
            discount=self.discount,
            amount=self.amount,
            batch_size=self.batch_size,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_sync_run_policy(code: str, label: str) -> DefaultSyncRunPolicy:
    """Starts a default sync run policy in status proposed."""
    return DefaultSyncRunPolicy(
        code=code,
        label=label,
        currency="",
        timezone="",
        discount=0.0,
        amount=0.0,
        batch_size=0,
        name="",
        status=DefaultSyncRunPolicyStatus.PROPOSED,
    )


class DefaultSyncRunPolicyRule(Protocol):
    """A rule a default sync run policy must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSyncRunPolicy) -> list[str]: ...


@dataclass
class DefaultSyncRunPolicyLabelLengthRule:
    max_length: int

    def check(self, item: DefaultSyncRunPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSyncRunPolicyCodeLengthRule:
    max_length: int

    def check(self, item: DefaultSyncRunPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSyncRunPolicyCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultSyncRunPolicy) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSyncRunPolicyValidator:
    """Runs every rule of a default sync run policy."""

    rules: list[DefaultSyncRunPolicyRule]

    def validate(self, item: DefaultSyncRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSyncRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSyncRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_sync_run_policy_validator() -> DefaultSyncRunPolicyValidator:
    return DefaultSyncRunPolicyValidator(
        rules=[DefaultSyncRunPolicyLabelLengthRule(max_length=32), DefaultSyncRunPolicyCodeLengthRule(max_length=120), DefaultSyncRunPolicyCurrencyLengthRule(max_length=16)],
    )


class DefaultSyncRunPolicyStore(Protocol):
    """Keeps default sync run policies by code."""

    def find(self, code: str) -> DefaultSyncRunPolicy | None: ...

    def save(self, item: DefaultSyncRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSyncRunPolicy]: ...


@dataclass
class MemoryDefaultSyncRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSyncRunPolicy]
    order: list[str]

    def find(self, code: str) -> DefaultSyncRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSyncRunPolicy) -> None:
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

    def list(self) -> list[DefaultSyncRunPolicy]:
        out: list[DefaultSyncRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_sync_run_policy_store() -> DefaultSyncRunPolicyStore:
    return MemoryDefaultSyncRunPolicyStore(items={}, order=[])


@dataclass
class CachedDefaultSyncRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSyncRunPolicyStore
    entries: dict[str, DefaultSyncRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSyncRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSyncRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSyncRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSyncRunPolicy]:
        return self.inner.list()


def new_cached_default_sync_run_policy_store(
    inner: MemoryDefaultSyncRunPolicyStore,
    ttl: int,
    clock: Clock,
) -> DefaultSyncRunPolicyStore:
    return CachedDefaultSyncRunPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSyncRunPolicyQuery:
    """Selects default sync run policies. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSyncRunPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSyncRunPolicy]) -> list[DefaultSyncRunPolicy]:
        matched: list[DefaultSyncRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_sync_run_policies(
    store: DefaultSyncRunPolicyStore,
    query: DefaultSyncRunPolicyQuery,
) -> list[DefaultSyncRunPolicy]:
    return query.apply(store.list())


@dataclass
class DefaultSyncRunPolicyView:
    """How screens and exports show a default sync run policy."""

    code: str
    label: str
    currency: str
    timezone: str
    discount: str
    amount_text: str
    batch_size: str
    name: str
    status_label: str


def to_default_sync_run_policy_view(item: DefaultSyncRunPolicy) -> DefaultSyncRunPolicyView:
    return DefaultSyncRunPolicyView(
        code=truncate(item.code, 64),
        label=item.label,
        currency=item.currency,
        timezone=truncate(item.timezone, 120),
        discount=format(item.discount, ".2f"),
        amount_text=format(item.amount, ".2f"),
        batch_size=str(item.batch_size),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_default_sync_run_policy_views(items: list[DefaultSyncRunPolicy]) -> list[DefaultSyncRunPolicyView]:
    views: list[DefaultSyncRunPolicyView] = []
    for item in items:
        views.append(to_default_sync_run_policy_view(item))
    return views


def sum_default_sync_run_policy_view(view: DefaultSyncRunPolicyView) -> float:
    parsed_discount = float(view.discount)
    parsed_amount = float(view.amount_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_discount + parsed_amount + float(parsed_batch_size)


@dataclass
class DefaultSyncRunPolicyReport:
    """Totals of default sync run policies by label."""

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


def build_default_sync_run_policy_report(
    title: str,
    items: list[DefaultSyncRunPolicy],
    clock: Clock,
) -> DefaultSyncRunPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSyncRunPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultSyncRunPolicyService:
    """Moves default sync run policies through their life cycle and keeps a journal of what it did."""

    store: DefaultSyncRunPolicyStore
    validator: DefaultSyncRunPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSyncRunPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSyncRunPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_default_sync_run_policy_service(
    store: DefaultSyncRunPolicyStore,
    clock: Clock,
) -> DefaultSyncRunPolicyService:
    return DefaultSyncRunPolicyService(
        store=store,
        validator=default_default_sync_run_policy_validator(),
        clock=clock,
        journal=[],
    )


def default_sync_run_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_sync_run_policy(score: float) -> str:
    """Names the band a default sync run policy score falls in."""
    if score < 10.3:
        return "minimal"
    if score < 59.0:
        return "ok"
    return "high"


def normalize_default_sync_run_policy_code(code: str) -> str:
    """Puts a default sync run policy code in its canonical DSRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSRP-"):
        return clean
    return f"DSRP-{clean.replace(' ', '-')}"


def probe_default_sync_run_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-sync-run-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_cursor_templates_for_policy(items: list[GlobalCursorTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_default_sync_run_policies_from_template(items: list[GlobalCursorTemplate]) -> list[DefaultSyncRunPolicy]:
    out: list[DefaultSyncRunPolicy] = []
    for item in items:
        derived = new_default_sync_run_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_default_sync_run_policy(item: DefaultSyncRunPolicy) -> str:
    return normalize_pending_cursor_window_code(item.code)
