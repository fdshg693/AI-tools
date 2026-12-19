"""What a device must have set up, read from the source's ``registry/device-setup.yaml``.

- ``load``: the file -> ``DeviceSetup`` (lenient about what a newer file may add)
- ``device``: what this device has (home, PATH, global manifest, Claude Code settings)
- ``checks``: one check -> ``CheckResult``; no setting's value ever leaves this module
- ``evaluate``: items -> states, for ``skill-tools doctor``
- ``related``: the items that belong to what was just installed

Nothing here writes, and nothing but ``<command> --version`` is run.
"""

from __future__ import annotations

from .device import Device
from .evaluate import ItemResult, evaluate
from .load import DEVICE_SETUP_FILENAME, DeviceSetup, Item, load_device_setup
from .related import Installed, related_items

__all__ = [
    "DEVICE_SETUP_FILENAME",
    "Device",
    "DeviceSetup",
    "Installed",
    "Item",
    "ItemResult",
    "evaluate",
    "load_device_setup",
    "related_items",
]
