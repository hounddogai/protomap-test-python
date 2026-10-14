"""Manual consent rules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualConsentRuleStatus(StrEnum):
    """Where a manual consent rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualConsentRule:
    """One manual consent rule, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    ceiling: float
    score: float
    revision: int
    attributes: dict[str, str]
    channel: str
    ratio: float
    priority: int
    floor_value: float
    status: ManualConsentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsentRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualConsentRuleStatus) -> bool:
        match self.status:
            case ManualConsentRuleStatus.CREATED:
                return next_ == ManualConsentRuleStatus.VALIDATED or next_ == ManualConsentRuleStatus.RETIRED
            case ManualConsentRuleStatus.VALIDATED:
                return next_ == ManualConsentRuleStatus.RETIRED
            case ManualConsentRuleStatus.PUBLISHED:
                match next_:
                    case ManualConsentRuleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consent rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.priority) * self.ceiling, 2)

    def copy(self) -> ManualConsentRule:
        return ManualConsentRule(
            code=self.code,
            name=self.name,
            locale=self.locale,
            ceiling=self.ceiling,
            score=self.score,
            revision=self.revision,
            attributes=self.attributes,
            channel=self.channel,
            ratio=self.ratio,
            priority=self.priority,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_consent_rule(code: str, name: str) -> ManualConsentRule:
    """Starts a manual consent rule in status created."""
    return ManualConsentRule(
        code=code,
        name=name,
        locale="",
        ceiling=0.0,
        score=0.0,
        revision=0,
        attributes={},
        channel="",
        ratio=0.0,
        priority=0,
        floor_value=0.0,
        status=ManualConsentRuleStatus.CREATED,
    )


class ManualConsentRuleRule(Protocol):
    """A rule a manual consent rule must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsentRule) -> list[str]: ...


@dataclass
class ManualConsentRuleLocaleLengthRule:
    max_length: int

    def check(self, item: ManualConsentRule) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentRuleRequiredLocaleRule:
    message: str

    def check(self, item: ManualConsentRule) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentRuleRequiredCodeRule:
    message: str

    def check(self, item: ManualConsentRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentRuleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsentRule) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ManualConsentRuleCodePrefixRule:
    prefix: str

    def check(self, item: ManualConsentRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConsentRuleValidator:
    """Runs every rule of a manual consent rule."""

    rules: list[ManualConsentRuleRule]

    def validate(self, item: ManualConsentRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsentRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsentRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consent_rule_validator() -> ManualConsentRuleValidator:
    return ManualConsentRuleValidator(
        rules=[ManualConsentRuleLocaleLengthRule(max_length=64), ManualConsentRuleRequiredLocaleRule(message="manual consent rule needs this field"), ManualConsentRuleRequiredCodeRule(message="manual consent rule needs a value"), ManualConsentRuleRevisionRangeRule(min=120, max=255), ManualConsentRuleCodePrefixRule(prefix="OPS")],
    )


class ManualConsentRuleStore(Protocol):
    """Keeps manual consent rules by code."""

    def find(self, code: str) -> ManualConsentRule | None: ...

    def save(self, item: ManualConsentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsentRule]: ...


@dataclass
class MemoryManualConsentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsentRule]
    order: list[str]

    def find(self, code: str) -> ManualConsentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsentRule) -> None:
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

    def list(self) -> list[ManualConsentRule]:
        out: list[ManualConsentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consent_rule_store() -> ManualConsentRuleStore:
    return MemoryManualConsentRuleStore(items={}, order=[])


@dataclass
class CachedManualConsentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsentRuleStore
    entries: dict[str, ManualConsentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsentRule]:
        return self.inner.list()


def new_cached_manual_consent_rule_store(
    inner: MemoryManualConsentRuleStore,
    ttl: int,
    clock: Clock,
) -> ManualConsentRuleStore:
    return CachedManualConsentRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualConsentRuleQuery:
    """Selects manual consent rules. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsentRule) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsentRule]) -> list[ManualConsentRule]:
        matched: list[ManualConsentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consent_rules(
    store: ManualConsentRuleStore,
    query: ManualConsentRuleQuery,
) -> list[ManualConsentRule]:
    return query.apply(store.list())


@dataclass
class ManualConsentRuleView:
    """How screens and exports show a manual consent rule."""

    code: str
    name: str
    locale: str
    ceiling_text: str
    score: str
    revision: str
    channel_text: str
    ratio: str
    priority: str
    floor_value: str
    status_label: str


def to_manual_consent_rule_view(item: ManualConsentRule) -> ManualConsentRuleView:
    return ManualConsentRuleView(
        code=item.code,
        name=truncate(item.name, 40),
        locale=item.locale,
        ceiling_text=format(item.ceiling, ".2f"),
        score=format(item.score, ".2f"),
        revision=str(item.revision),
        channel_text=item.channel,
        ratio=format(item.ratio, ".2f"),
        priority=str(item.priority),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_consent_rule_views(items: list[ManualConsentRule]) -> list[ManualConsentRuleView]:
    views: list[ManualConsentRuleView] = []
    for item in items:
        views.append(to_manual_consent_rule_view(item))
    return views


def sum_manual_consent_rule_view(view: ManualConsentRuleView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_score = float(view.score)
    parsed_revision = int(view.revision)
    return parsed_ceiling + parsed_score + float(parsed_revision)


@dataclass
class ManualConsentRuleReport:
    """Totals of manual consent rules by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_manual_consent_rule_report(
    title: str,
    items: list[ManualConsentRule],
    clock: Clock,
) -> ManualConsentRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualConsentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualConsentRuleManager:
    """Moves manual consent rules through their life cycle and keeps a journal of what it did."""

    store: ManualConsentRuleStore
    validator: ManualConsentRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consent rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConsentRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consent rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConsentRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_manual_consent_rule_manager(store: ManualConsentRuleStore, clock: Clock) -> ManualConsentRuleManager:
    return ManualConsentRuleManager(
        store=store,
        validator=default_manual_consent_rule_validator(),
        clock=clock,
        journal=[],
    )


def manual_consent_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59776.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59776.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_consent_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_consent_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
