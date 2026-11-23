"""imagegen: image generation CLI for AI agents (generate / models / config).

stdout carries only results: one JSON line per written image for ``generate`` (or a
human-readable line with ``--human``), the model table/JSON, or the config description.
Notes about conversions, the cost estimate, retries and errors go to stderr.
Exit codes: 0 ok, 1 runtime error (settings, API, file), 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from imagegen_core import config, models, output, plan
from imagegen_core.models import ModelError
from imagegen_core.providers import ProviderError, make_provider
from imagegen_core.providers.base import DEFAULT_TIMEOUT

TOOL_ROOT = Path(__file__).resolve().parent
EXIT_OK, EXIT_ERROR, EXIT_USAGE = 0, 1, 2


class UsageError(ValueError):
    pass


def tool_version() -> str:
    manifest = TOOL_ROOT / "pyproject.toml"
    if manifest.is_file():
        return str(tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]["version"])
    from importlib.metadata import version

    return version("imagegen")


def eprint(message: str) -> None:
    print(f"imagegen: {message}", file=sys.stderr)


# --- subcommands -------------------------------------------------------------------------


def cmd_config(_: argparse.Namespace) -> int:
    print("\n".join(config.describe()))
    return EXIT_OK


def cmd_models(args: argparse.Namespace) -> int:
    specs = [m for m in models.MODELS.values() if not args.provider or m.provider == args.provider]
    if args.json:
        rows = []
        for m in specs:
            row = {
                "id": m.id,
                "provider": m.provider,
                "description": m.description,
                "formats": list(m.formats),
                "transparent": m.transparent,
                "max_n": m.max_n,
            }
            if m.provider == "openai":
                row["qualities"] = list(m.qualities)
                row["est_tokens_1024"] = m.tokens_1024
                row["usd_per_m_image_output"] = models.OPENAI_IMAGE_OUTPUT_PER_M
            else:
                row["aspects"] = list(m.aspects)
                row["image_sizes"] = {
                    s: {
                        "tokens": t,
                        "usd": round(models.gemini_estimate_cost(m, s), 4),
                        "dims_16_9": "x".join(map(str, models.gemini_dimensions("16:9", s))),
                    }
                    for s, t in m.image_sizes.items()
                }
                row["usd_per_m_image_output"] = m.image_output_per_m
            rows.append(row)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return EXIT_OK
    for m in specs:
        print(f"{m.id}  [{m.provider}]  {m.description}")
        if m.provider == "openai":
            prices = ", ".join(
                f"{q} ≈ ${t * models.OPENAI_IMAGE_OUTPUT_PER_M / 1e6:.3f}"
                for q, t in m.tokens_1024.items()
            )
            print(f"    quality: {prices}（1024x1024 の概算）")
            print(
                "    寸法: --size WxH（16 の倍数・長辺 ≤3840・比 1:3〜3:1）か --aspect/--resolution"
            )
        else:
            prices = ", ".join(
                f"{s} ≈ ${models.gemini_estimate_cost(m, s):.3f}" for s in m.image_sizes
            )
            print(f"    resolution: {prices}")
            print(f"    aspect: {' '.join(m.aspects)}")
        extra = "透過可" if m.transparent else "透過不可"
        print(f"    形式: {'/'.join(m.formats)}・{extra}・-n ≤ {m.max_n}")
    return EXIT_OK


def _read_prompt(args: argparse.Namespace) -> str:
    if args.prompt_file:
        if args.prompt is not None:
            raise UsageError("PROMPT と --prompt-file は同時に使えません")
        try:
            text = Path(args.prompt_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise config.ConfigError(f"プロンプトファイル {args.prompt_file} を読めません: {exc}")
    elif args.prompt is not None and args.prompt != "-":
        text = args.prompt
    elif args.prompt is None and sys.stdin.isatty():
        raise UsageError("プロンプトを引数・標準入力・--prompt-file のどれかで渡してください")
    else:
        text = sys.stdin.read()
    text = text.strip()
    if not text:
        raise UsageError("プロンプトが空です")
    return text


def _choose_provider(args: argparse.Namespace, settings: config.Settings) -> tuple[str, str]:
    if args.model:
        inferred = models.provider_of(args.model)
        if inferred is None:
            models.get_model(args.model)  # raises with the known list
        if args.provider and args.provider != inferred:
            raise UsageError(
                f"モデル {args.model} は {inferred} のモデルです（--provider {args.provider} と合いません）"
            )
        return str(inferred), args.model
    provider = args.provider or settings.provider
    return provider, settings.model_for(provider)


def cmd_generate(args: argparse.Namespace) -> int:
    prompt = _read_prompt(args)
    settings = config.load_settings()
    try:
        provider, model_id = _choose_provider(args, settings)
        out_arg = Path(args.out) if args.out else None
        fmt = output.choose_format(out_arg, args.format)
        p = plan.build_plan(
            plan.Options(
                prompt=prompt,
                provider=provider,
                model=model_id,
                format=fmt,
                n=args.n,
                quality=args.quality,
                default_quality=settings.quality,
                compression=args.compression,
                background=args.background,
                size=args.size,
                aspect=args.aspect,
                resolution=args.resolution,
                params=args.param or [],
            )
        )
    except (ModelError, output.OutputError) as exc:
        raise UsageError(str(exc)) from exc

    for note in p.notes:
        eprint(note)
    max_cost = args.max_cost if args.max_cost is not None else settings.max_cost
    w, h = p.expected_size
    eprint(
        f"{provider}/{model_id} で {args.n} 枚生成します（{w}x{h}、見込み ${p.estimate_usd:.3f}）"
    )
    if max_cost is not None and p.estimate_usd > max_cost:
        raise config.ConfigError(
            f"見込み費用 ${p.estimate_usd:.3f} が上限 ${max_cost:.3f} を超えるため止めました"
            "（品質・寸法・枚数を下げるか、--max-cost を上げてください）"
        )

    paths = output.resolve_paths(out_arg, fmt, args.n, settings.output_dir, prompt)
    output.check_overwrite(paths, args.force, not args.no_sidecar)
    if args.dry_run:
        for path in paths:
            print(json.dumps({"path": str(path), "dry_run": True}, ensure_ascii=False))
        return EXIT_OK

    key = config.api_key(provider, settings)
    client = make_provider(
        provider,
        api_key=key,
        user_agent=f"imagegen/{tool_version()}",
        timeout=args.timeout,
        on_retry=eprint,
    )
    try:
        result = client.generate(p.request)
    finally:
        client.close()

    if len(result.images) != len(paths):
        eprint(f"警告: {len(paths)} 枚を頼みましたが {len(result.images)} 枚が返りました")
    per_image = (result.cost_usd / len(result.images)) if result.cost_usd is not None else None
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for i, (image, path) in enumerate(zip(result.images, paths)):
        data, width, height, converted = output.encode(image.data, fmt, args.compression)
        if converted:
            eprint(f"{path.name}: 受け取った {image.mime_type} を {fmt} で書き出しました")
        output.write_bytes(path, data)
        record = {
            "path": str(path),
            "width": width,
            "height": height,
            "bytes": len(data),
            "format": fmt,
            "provider": provider,
            "model": model_id,
            "cost_usd": round(per_image, 5) if per_image is not None else None,
        }
        if p.requested_size:
            record["requested_size"] = "x".join(map(str, p.requested_size))
        if not args.no_sidecar:
            sidecar = {
                **record,
                "cost_basis": result.cost_basis,
                "prompt": prompt,
                "options": {
                    "quality": p.request.quality,
                    "size": args.size,
                    "aspect": p.request.aspect or args.aspect,
                    "resolution": p.request.image_size or args.resolution,
                    "background": args.background,
                    "compression": args.compression,
                    "n": args.n,
                    "index": i + 1,
                    "params": p.request.params,
                },
                "request": result.request_body,
                "revised_prompt": image.revised_prompt,
                "model_text": image.text,
                "usage": result.usage,
                "created_at": created,
                "imagegen_version": tool_version(),
            }
            record["sidecar"] = str(output.write_sidecar(path, sidecar))
        if args.human:
            cost = f"${per_image:.4f}" if per_image is not None else "費用不明"
            print(f"{path}  {width}x{height}  {len(data):,} bytes  {cost}")
        else:
            print(json.dumps(record, ensure_ascii=False))
    if result.cost_usd is not None:
        basis = "応答の使用量" if result.cost_basis == "usage" else "寸法ごとの表"
        eprint(f"費用の概算 ${result.cost_usd:.4f}（{basis}から計算）")
    return EXIT_OK


# --- parser ------------------------------------------------------------------------------

AI_HELP_NOTES = """\
メモ（エージェント向け）:
- 出力: generate は書き出した画像ごとに 1 行の JSON（path・width・height・bytes・format・provider・
  model・cost_usd・sidecar）を標準出力に出す。変換の通知・見込み費用・再試行・エラーは標準エラー。
- 画像そのものを Read しないで済むよう、結果の判断は JSON とサイドカー（<name>.json。プロンプト・
  全オプション・API への送信内容・使用量）で行う。
- 出力先: -o 省略時は git ルート基準の temp/imagegen/<プロンプトの英数字>-<日時>.png（output_dir で変更可）。
  -o の拡張子（.png / .jpg / .webp）から形式を決める。--format と食い違うとエラー。既存ファイルは --force
  が無ければ上書きしない。-n 2 以上は name-1.png, name-2.png。
- プロバイダ: 既定は openai（gpt-image-2.5-flare・quality medium）。--model から自動で決まる。
  `imagegen models` で一覧と概算単価。
- 寸法: --size WxH か、--aspect 16:9 と --resolution 1K|2K|4K。OpenAI は WxH を直接作る（16 の倍数・
  長辺 3840 以下・比 1:3〜3:1）。Gemini はアスペクト比 × 段階の固定寸法（16:9 の 1K は 1376x768）なので、
  --size は最も近い比と段階に変換し、何をしたかを標準エラーに出す（指定寸法へのリサイズはしない）。
- Gemini で使えない指定はエラー: --background transparent（透過は openai の png/webp）、auto 以外の --quality。
  webp は変換して書き出す。-n は 1 枚ずつ並列に呼ぶ。
- 画像に文字（見出し・ラベル）を描かせない。文字は HTML 側で書く（崩れやすく、直すたびに費用がかかる）。
- 費用: 呼ぶ前に見込みを出し、--max-cost（または設定 max_cost）を超えたら止める。--dry-run は API を
  呼ばずに出力先と見込みだけを出す。
- プロバイダ固有の値は --param key=value（値は JSON として読めれば JSON）。例: OpenAI の
  --param moderation=low、2.6 の --param complexity=low、Gemini の --param thinking_level=high。
- キーは OPENAI_API_KEY / GEMINI_API_KEY かグローバル設定から読む。確認は `imagegen config`（値は出さない）。
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="imagegen",
        description="画像生成 CLI（OpenAI / Gemini）。画像・サイドカー JSON・費用の概算を出す",
    )
    parser.add_argument("--version", action="store_true", help="版数を表示して終了する")
    parser.add_argument(
        "--ai-help",
        action="store_true",
        help="エージェント向けに全サブコマンドの使い方と注意点を表示する",
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p_config = sub.add_parser("config", help="読み込んだ設定ファイルと各設定値の出どころを表示する")
    p_config.set_defaults(func=cmd_config)

    p_models = sub.add_parser("models", help="使えるモデルと、指定できる値・概算単価の一覧")
    p_models.add_argument("--provider", choices=config.PROVIDERS)
    p_models.add_argument("--json", action="store_true", help="JSON で出す")
    p_models.set_defaults(func=cmd_models)

    p_gen = sub.add_parser("generate", help="プロンプトから画像ファイルを作る")
    p_gen.add_argument("prompt", nargs="?", help="プロンプト。省略か - で標準入力から読む")
    p_gen.add_argument("--prompt-file", metavar="FILE", help="プロンプトをファイルから読む")
    p_gen.add_argument(
        "-o", "--out", help="出力ファイル（.png / .jpg / .webp）。省略時は output_dir"
    )
    p_gen.add_argument(
        "--provider", choices=config.PROVIDERS, help="既定は設定の provider（openai）"
    )
    p_gen.add_argument("--model", help="モデル ID（imagegen models）。指定するとプロバイダも決まる")
    p_gen.add_argument("--size", help="寸法 WxH（例: 1536x1024）")
    p_gen.add_argument("--aspect", help="アスペクト比 W:H（例: 16:9）")
    p_gen.add_argument("--resolution", help="段階 1K / 2K / 4K（Gemini は 512 も）")
    p_gen.add_argument(
        "--quality", choices=plan.QUALITY_CHOICES, help="OpenAI の品質（既定 medium）"
    )
    p_gen.add_argument("--format", help="png / jpeg / webp（省略時は -o の拡張子、無ければ png）")
    p_gen.add_argument("--compression", type=int, help="jpeg / webp の圧縮率 0〜100")
    p_gen.add_argument("--background", choices=plan.BACKGROUND_CHOICES, help="transparent で透過")
    p_gen.add_argument("-n", type=int, default=1, help="枚数（既定 1）")
    p_gen.add_argument(
        "--param", action="append", metavar="KEY=VALUE", help="プロバイダ固有の値を素通しする"
    )
    p_gen.add_argument("--max-cost", type=float, help="見込み費用（USD）の上限。超えたら呼ばない")
    p_gen.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="1 リクエストの秒数（既定 180）"
    )
    p_gen.add_argument("--force", action="store_true", help="既存ファイルを上書きする")
    p_gen.add_argument("--no-sidecar", action="store_true", help="サイドカー JSON を書かない")
    p_gen.add_argument("--human", action="store_true", help="JSON ではなく人向けの 1 行で出す")
    p_gen.add_argument(
        "--dry-run", action="store_true", help="API を呼ばずに出力先と見込み費用だけを出す"
    )
    p_gen.set_defaults(func=cmd_generate)
    return parser


def print_ai_help(parser: argparse.ArgumentParser) -> None:
    print(parser.format_help().rstrip())
    sub_action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    for name, sub in sub_action.choices.items():
        print(f"\n## imagegen {name}\n")
        print(sub.format_help().rstrip())
    print()
    print(AI_HELP_NOTES.rstrip())


def main(argv: list[str] | None = None) -> int:
    args_list = sys.argv[1:] if argv is None else argv
    if args_list == ["--version"]:
        print(f"imagegen {tool_version()}")
        return EXIT_OK
    parser = build_parser()
    args = parser.parse_args(args_list)
    if args.version:
        print(f"imagegen {tool_version()}")
        return EXIT_OK
    if args.ai_help:
        print_ai_help(parser)
        return EXIT_OK
    if not getattr(args, "func", None):
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    try:
        return args.func(args)
    except UsageError as exc:
        eprint(f"エラー: {exc}")
        return EXIT_USAGE
    except (config.ConfigError, ProviderError, OSError) as exc:
        eprint(f"エラー: {exc}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
