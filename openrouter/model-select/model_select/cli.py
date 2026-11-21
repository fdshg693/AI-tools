"""``model-select``のエントリポイント。

設定読込 -> fetch -> scope -> pricing算出 -> レコードlist -> render -> ファイル書き出し

プロバイダ絞り込み・bucket分け・Pareto最適フィルタはHTML側（埋め込みJS）で動的に行うため、ここでは行わない。
"""

from __future__ import annotations

from datetime import datetime
import math
from pathlib import Path
import tomllib

from model_select.fetch import fetch_models
from model_select.pricing import per_million_tokens, worst_case_price_per_token
from model_select.render import render_report
from model_select.scope import filter_in_scope

DEFAULT_INTELLIGENCE_INDEX_FLOOR = 20

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "output" / "report.html"
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.toml"


def load_floor(path: Path) -> float:
    """ローカル設定がなければ既定値を使い、不正な設定は明示的に拒否する。"""
    if not path.exists():
        return DEFAULT_INTELLIGENCE_INDEX_FLOOR
    try:
        with path.open("rb") as config_file:
            config = tomllib.load(config_file)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"設定ファイル {path} を読み込めません: {exc}") from exc
    floor = config.get("intelligence_index_floor", DEFAULT_INTELLIGENCE_INDEX_FLOOR)
    if (
        isinstance(floor, bool)
        or not isinstance(floor, (int, float))
        or not math.isfinite(floor)
        or floor < 0
    ):
        raise ValueError(f"{path}: intelligence_index_floor は0以上の有限数を指定してください")
    return floor


def _intelligence_index(model: dict) -> float:
    return model["benchmarks"]["artificial_analysis"]["intelligence_index"]


def _build_record(model: dict) -> dict:
    model_id = model["id"]
    return {
        "id": model_id,
        "name": model.get("name", model_id),
        "provider": model_id.split("/", 1)[0],
        "intelligence_index": _intelligence_index(model),
        "price_prompt_per_million": per_million_tokens(worst_case_price_per_token(model, "prompt")),
        "price_completion_per_million": per_million_tokens(
            worst_case_price_per_token(model, "completion")
        ),
    }


def main() -> None:
    try:
        floor = load_floor(CONFIG_PATH)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    models = filter_in_scope(fetch_models(floor), floor)
    records = [_build_record(model) for model in models]

    html_report = render_report(datetime.now().astimezone(), records, floor=floor)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(html_report, encoding="utf-8")
    print(str(OUTPUT_PATH))


if __name__ == "__main__":
    main()
