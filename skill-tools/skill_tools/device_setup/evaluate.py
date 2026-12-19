"""Judge device-setup items: one state per item."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ..config import DoctorConfig, user_config_path
from ..models import InstallError
from .checks import MANUAL, MISSING, OK, UNKNOWN, CheckResult, combine_all, config_key_at, run_check
from .device import Device
from .load import Item

SKIPPED = "skipped"
NOT_APPLICABLE = "n/a"
STATES = (OK, MISSING, MANUAL, SKIPPED, NOT_APPLICABLE, UNKNOWN)

OWN_CONFIG_ITEM = "skill-tools-config"
"""skill-tools' own global config: judged at the place it is really read from
(``%APPDATA%`` / ``XDG_CONFIG_HOME`` may move it), not at the registry's path."""


@dataclass(frozen=True)
class ItemResult:
    item: Item
    state: str
    details: tuple[str, ...] = ()
    other_profile: bool = False
    """Not checked because it belongs to a profile this device does not have."""

    @property
    def fails(self) -> bool:
        return self.item.required and self.state in (MISSING, UNKNOWN)

    @property
    def conditional(self) -> bool:
        """Open, but only matters under ``when.note``, which no program can judge."""

        return self.item.note is not None and self.state in (MISSING, MANUAL, UNKNOWN)

    @property
    def shown(self) -> bool:
        return self.state in (MISSING, MANUAL, UNKNOWN) and not self.conditional


def _condition_holds(condition: dict, device: Device) -> bool:
    """One entry of ``when.any``; ``ValueError`` for a condition this version does not know."""

    if set(condition) == {"command"}:
        return device.has_command(str(condition["command"]))
    if set(condition) == {"skill"}:
        return condition["skill"] in device.skills()
    if "hook" in condition and set(condition) <= {"hook", "agent"}:
        wanted, agent = condition["hook"], condition.get("agent")
        return any(
            wanted in ("*", hook_id) and agent in (None, hook_agent)
            for hook_id, hook_agent in device.hooks()
        )
    raise ValueError("unknown condition")


def _applies(item: Item, device: Device, *, assume: bool) -> CheckResult | None:
    """None when the item applies, else why it does not (``n/a``) or cannot be told."""

    unknown_keys = set(item.when) - {"os", "any", "note"}
    if unknown_keys:
        return CheckResult(UNKNOWN, ("a condition this skill-tools does not know; update it",))
    systems = item.when.get("os")
    if systems is not None and device.os not in systems:
        return CheckResult(NOT_APPLICABLE, (f"only on {', '.join(map(str, systems))}",))
    if "any" not in item.when or assume:
        return None
    problem = None
    for condition in item.conditions():
        try:
            if _condition_holds(condition, device):
                return None
        except ValueError:
            problem = "a condition this skill-tools does not know; update it"
        except (InstallError, OSError):
            problem = "the manifest of the user-wide installs could not be read"
    if problem is not None:
        return CheckResult(UNKNOWN, (problem,))
    wanted = ", ".join(" ".join(map(str, c.values())) for c in item.conditions())
    return CheckResult(NOT_APPLICABLE, (f"none of these is installed: {wanted}",))


def evaluate_item(
    item: Item, device: Device, settings: DoctorConfig, *, assume: bool = False
) -> ItemResult:
    """``assume`` takes ``when.any`` as met (something that needs the item was just installed)."""

    if item.profile is not None and item.profile != settings.profile:
        detail = f"only with doctor.profile: {item.profile}"
        return ItemResult(item, NOT_APPLICABLE, (detail,), other_profile=True)
    if item.id in settings.skip:
        return ItemResult(item, SKIPPED, (settings.skip[item.id],))
    if item.scope == "checkout" and device.repo_root is None:
        return ItemResult(item, NOT_APPLICABLE, ("only for a local clone (source.type: local)",))
    verdict = _applies(item, device, assume=assume)
    if verdict is None:
        if item.profile is not None and device.repo_root is None:
            detail = "needs a local clone of the source (source.type: local)"
            verdict = CheckResult(UNKNOWN, (detail,))
        elif item.id == OWN_CONFIG_ITEM:
            verdict = config_key_at(user_config_path(), ["source.type"], device)
        else:
            verdict = combine_all([run_check(check, device) for check in item.checks])
    return ItemResult(item, verdict.state, verdict.details)


def evaluate(items: Iterable[Item], device: Device, settings: DoctorConfig) -> list[ItemResult]:
    return [evaluate_item(item, device, settings) for item in items]
