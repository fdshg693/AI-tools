"""テストは端末ごとの models.json（gitignore）ではなく、コミット済みの example を読む。"""

from __future__ import annotations

import aim_cli

aim_cli.MODELS_PATH = aim_cli.SCRIPT_DIR / "models.json.example"
