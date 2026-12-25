"""The delimiter format of a SKILL.md YAML frontmatter."""

from __future__ import annotations

import re

FRONTMATTER = re.compile(r"\A---\r?\n(?P<body>.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)
