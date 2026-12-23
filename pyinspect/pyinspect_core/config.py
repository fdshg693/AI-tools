"""Shared constants: exit codes, cache defaults, timeouts."""

from __future__ import annotations

EXIT_SUCCESS = 0
EXIT_RUNTIME_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_FOUND = 3
EXIT_METADATA_ONLY = 4
EXIT_IMPORT_FAILED = 5
EXIT_SYMBOL_NOT_FOUND = 6

PACKAGE_NAME = "pyinspect-cli"
USER_AGENT_PREFIX = "pyinspect"

DEFAULT_OUTPUT_DIR = "temp/py-inspect"
OUTPUT_DIR_ENV = "PYINSPECT_OUTPUT_DIR"
MAX_BYTES_ENV = "PYINSPECT_MAX_BYTES"
DEFAULT_MAX_BYTES = 50_000_000
# An sdist may unpack to this many times the download limit.
SDIST_UNPACK_RATIO = 10

DEFAULT_HTTP_TIMEOUT = 30.0

# `--import` installs the dependencies too, so downloads can take minutes. The import
# itself runs arbitrary code; a hang should not keep the CLI process alive.
INSTALL_TIMEOUT_SECONDS = 300
IMPORT_TIMEOUT_SECONDS = 60
# Skip dependency releases younger than this (maintenance/docs/dependency-policy.md).
DEPENDENCY_COOLDOWN_DAYS = 7
IMPORT_REASON_LIMIT = 500

TREE_ENTRY_LIMIT = 2000
# UTF-8 size of the file tree section. A larger tree is folded by depth.
TREE_BYTE_LIMIT = 25_000
RECOMMENDED_PATH_LIMIT = 8

# Source files worth searching instead of reading in full.
LARGE_FILE_BYTES = 50_000
LARGE_FILE_LIMIT = 10

# Display limits of the static public surface; the analysis itself keeps every name.
SURFACE_ROOT_LIMIT = 8
SURFACE_NAME_LIMIT = 200
SURFACE_LINE_LIMIT = 160
# Longest chain of re-exports to follow.
SURFACE_RESOLVE_DEPTH = 20

# Output limits of `--symbol`. Some signatures carry whole documentation strings.
SYMBOL_MATCH_LIMIT = 50
SYMBOL_SIGNATURE_LIMIT = 1000

# Output limits of `--diff`, for each list of added, removed, or changed items.
DIFF_FILE_LIMIT = 200
DIFF_NAME_LIMIT = 200
DIFF_MEMBER_LIMIT = 200
# Other classes named next to a difference that they share.
DIFF_CLASS_LIMIT = 5
# A longer signature is shown only around its first difference.
DIFF_SIGNATURE_LIMIT = 300
DIFF_CONTEXT_CHARS = 60
# UTF-8 size of the whole file. Above it, added and changed items are listed by name only.
# Below 50,000 so that CRLF line ends still fit.
DIFF_BYTE_LIMIT = 48_000

PYPI_JSON_BASE = "https://pypi.org/pypi"
