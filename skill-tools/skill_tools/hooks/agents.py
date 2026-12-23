"""Static per-agent attributes for every supported hook agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class AgentSpec:
    install_dir: str
    """Project-scope hook directory."""
    global_install_dir: str | None
    """Home-relative hook directory for ``--global``; ``None`` refuses ``--global``."""
    registration_file: str | None
    """Fixed project-scope registration file."""
    global_registration_file: str | None
    registration_keys: frozenset[str]
    """Keys allowed in the catalog's ``registrations``."""
    versioned: bool = False
    """The registration file is ``{version: 1, hooks: {...}}`` with flat entries."""
    grouping: Literal["always", "matcher", "never"] = "never"
    """When an entry goes into a ``{matcher?, hooks: [...]}`` group.

    ``"matcher"`` groups only when a matcher is given.
    """


# registration_keys mirrors agent-tooling's builder: tool-specific registration
# values only. The command string is never part of the catalog; the installer
# builds it.
AGENT_SPECS: dict[str, AgentSpec] = {
    "claude": AgentSpec(
        install_dir=".claude/hooks",
        global_install_dir=".claude/hooks",
        # The project-scope file depends on HooksConfig.claude_settings_file.
        registration_file=None,
        global_registration_file=".claude/settings.json",
        registration_keys=frozenset({"event", "matcher", "timeout", "statusMessage", "async"}),
        grouping="always",
    ),
    "codex": AgentSpec(
        install_dir=".codex/hooks",
        global_install_dir=".codex/hooks",
        registration_file=".codex/hooks.json",
        global_registration_file=".codex/hooks.json",
        registration_keys=frozenset(
            {"event", "matcher", "timeout", "statusMessage", "additionalContextLimit", "async"}
        ),
        grouping="always",
    ),
    "cursor": AgentSpec(
        install_dir=".cursor/hooks",
        global_install_dir=".cursor/hooks",
        registration_file=".cursor/hooks.json",
        global_registration_file=".cursor/hooks.json",
        registration_keys=frozenset({"event", "matcher", "timeout"}),
        versioned=True,
    ),
    "antigravity": AgentSpec(
        install_dir=".agents/hooks",
        global_install_dir=".gemini/config/hooks",
        registration_file=".agents/hooks.json",
        global_registration_file=".gemini/config/hooks.json",
        registration_keys=frozenset({"event", "matcher", "timeout"}),
        grouping="matcher",
    ),
    "copilot": AgentSpec(
        install_dir=".github/hooks/agent-tooling",
        global_install_dir=".copilot/hooks/agent-tooling",
        registration_file=".github/hooks/agent-tooling.json",
        global_registration_file=".copilot/hooks/agent-tooling.json",
        registration_keys=frozenset({"event", "matcher", "timeout"}),
        versioned=True,
    ),
    "kilo": AgentSpec(
        install_dir=".kilo/plugin",
        global_install_dir=".config/kilo/plugin",
        # Placing the plugin enables it, so there is no registration file.
        registration_file=None,
        global_registration_file=None,
        registration_keys=frozenset(),
    ),
}
