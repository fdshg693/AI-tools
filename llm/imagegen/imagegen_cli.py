"""imagegen: image generation CLI for AI agents (generate / batch / inspect / models / config).

stdout carries only results: one JSON line per written (``generate``), planned / written /
skipped (``batch``, then one summary line) or inspected (``inspect``) image (or human-readable lines with ``--human``), the model table/JSON, or
the config description.
Notes about conversions, the cost estimate, retries and errors go to stderr.
Exit codes: 0 ok, 1 runtime error (settings, API, file), 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from imagegen_core import batch, config, models, output, plan, postprocess, refs, runner, tokens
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
            raise config.ConfigError(
                f"プロンプトファイル {args.prompt_file} を読めません: {exc}"
            ) from exc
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


def _fit_target(args: argparse.Namespace, fmt: str) -> tuple[int, int] | None:
    """Validate ``--fit`` / ``--pad-color`` before any API call; the target size or None."""
    if args.pad_color is not None and args.fit != "pad":
        raise UsageError("--pad-color は --fit pad のときだけ使えます")
    if args.fit == "none":
        return None
    if not args.size:
        raise UsageError(f"--fit {args.fit} には合わせる寸法 --size WxH が要ります")
    try:
        postprocess.parse_color(args.pad_color, fmt)
        return models.parse_size(args.size)
    except (postprocess.PostprocessError, ModelError) as exc:
        raise UsageError(str(exc)) from exc


def _write_preview(path: Path, img, max_edge: int, tier: str, force: bool) -> dict[str, object]:
    try:
        return runner.write_preview(path, img, max_edge, tier, force)
    except postprocess.PostprocessError as exc:
        raise UsageError(str(exc)) from exc


def _human_line(record: dict) -> str:
    if record.get("summary"):
        cost = record.get("cost_usd", record.get("estimate_usd"))
        label = "費用" if "cost_usd" in record else "見込み"
        return (
            f"合計: {record['images']} 枚（生成 {record['generated']}・"
            f"スキップ {record['skipped']}・失敗 {record['failed']}"
            + (f"・予定 {record['planned']}" if "planned" in record else "")
            + f"）  {label} ${cost:.4f}  縮小版の合計 ≈{record['preview_tokens_estimate_total']:,} tok"
        )
    parts = [record["path"]]
    if "id" in record:
        parts.insert(0, f"[{record['id']}] {record.get('status', '')}".rstrip())
    if "width" in record:
        parts.append(f"{record['width']}x{record['height']}")
    if "bytes" in record:
        parts.append(f"{record['bytes']:,} bytes")
    if "tokens_estimate" in record:
        read = f"→{record['read_size']}" if "read_size" in record else ""
        parts.append(f"≈{record['tokens_estimate']:,} tok{read}")
    if record.get("cost_usd") is not None:
        parts.append(f"${record['cost_usd']:.4f}")
    lines = ["  ".join(parts)]
    if "preview" in record:
        lines.append(
            f"  preview: {record['preview']}  {record['preview_size']}  "
            f"≈{record['preview_tokens_estimate']:,} tok"
        )
    lines += [f"  注意: {w}" for w in record.get("read_warnings", [])]
    if "error" in record:
        lines.append(f"  エラー: {record['error']}")
    return "\n".join(lines)


def cmd_inspect(args: argparse.Namespace) -> int:
    """Dimensions, bytes and token estimates of existing images (no settings, no keys)."""
    failed = False
    for name in args.files:
        record = _inspect_one(Path(name), args)
        failed |= "error" in record
        print(_human_line(record) if args.human else json.dumps(record, ensure_ascii=False))
    return EXIT_ERROR if failed else EXIT_OK


def _inspect_one(path: Path, args: argparse.Namespace) -> dict:
    record: dict = {"path": str(path.expanduser().resolve())}
    if not path.is_file():
        record["error"] = "ファイルがありません"
        return record
    record["bytes"] = path.stat().st_size
    if path.suffix.lower() == ".svg":
        record["format"] = "svg"
        record["read_warnings"] = [
            "SVG は Claude が画像として読めない（Read はテキストとして読む）。"
            "見た目を確かめるならラスター画像に書き出す"
        ]
        return record
    try:
        with Image.open(path) as img:
            img.load()
            frames = getattr(img, "n_frames", 1)
            record |= {
                "width": img.width,
                "height": img.height,
                "format": (img.format or "").lower(),
                "mode": img.mode,
            }
            if frames > 1:
                record["frames"] = frames
            record |= output.token_fields(
                img.width,
                img.height,
                args.token_tier,
                pil_format=img.format,
                mode=img.mode,
                frames=frames,
                size_bytes=record["bytes"],
            )
            if args.preview:
                try:
                    record |= _write_preview(
                        path, img, args.preview_size, args.token_tier, args.force
                    )
                except output.OverwriteError as exc:
                    record["error"] = str(exc)
    except (UnidentifiedImageError, OSError) as exc:
        record["error"] = f"画像として読めません: {exc}"
    return record


def _check_preview_size(size: int | None) -> None:
    if size is not None and size < 16:
        raise UsageError("--preview-size は 16 以上にしてください")


def _client_factory(args: argparse.Namespace, settings: config.Settings):
    def make(provider: str):
        return make_provider(
            provider,
            api_key=config.api_key(provider, settings),
            user_agent=f"imagegen/{tool_version()}",
            timeout=args.timeout,
            on_retry=eprint,
        )

    return make


def _announce_plan(
    args: argparse.Namespace,
    loaded: refs.LoadedRefs,
    p: plan.Plan,
    target: tuple[int, int] | None,
) -> None:
    """Print the conversion notes and what is about to be generated to stderr."""
    for note in loaded.notes + p.notes:
        eprint(note)
    if p.requested_size:
        rw, rh = p.requested_size
        if target:
            eprint(f"生成後に --fit {args.fit} で {rw}x{rh} に合わせます")
        else:
            eprint(
                f"{rw}x{rh} に合わせるなら --fit crop（中央で切る）か --fit pad（余白）を付けます"
            )
    w, h = p.expected_size
    mode = f"参照画像 {len(loaded.images)} 枚で編集・" if loaded.images else ""
    eprint(
        f"{p.provider}/{p.request.model} で {mode}{args.n} 枚生成します"
        f"（{w}x{h}、見込み ${p.estimate_usd:.3f}）"
    )


def _sidecar_options(
    args: argparse.Namespace, p: plan.Plan, ref_paths: list[Path], mask_path: Path | None
) -> dict[str, object]:
    """The generation options recorded in the sidecar JSON."""
    return {
        "quality": p.request.quality,
        "size": args.size,
        "aspect": p.request.aspect or args.aspect,
        "resolution": p.request.image_size or args.resolution,
        "background": args.background,
        "compression": args.compression,
        "fit": args.fit,
        "pad_color": args.pad_color,
        "n": args.n,
        "params": p.request.params,
        "refs": [str(r.resolve()) for r in ref_paths],
        "mask": str(mask_path.resolve()) if mask_path else None,
    }


def _generate_and_write(
    args: argparse.Namespace, settings: config.Settings, provider: str, job: runner.Job
) -> None:
    """Call the API for the job, write the results and report the cost."""
    client = _client_factory(args, settings)(provider)
    try:
        result = client.generate(job.plan.request)
    finally:
        client.close()
    for record in runner.write_results(job, result, eprint, tool_version()):
        print(_human_line(record) if args.human else json.dumps(record, ensure_ascii=False))
    if result.cost_usd is not None:
        basis = "応答の使用量" if result.cost_basis == "usage" else "寸法ごとの表"
        eprint(f"費用の概算 ${result.cost_usd:.4f}（{basis}から計算）")


def cmd_generate(args: argparse.Namespace) -> int:
    prompt = _read_prompt(args)
    settings = config.load_settings()
    ref_paths = [Path(r).expanduser() for r in args.ref or []]
    mask_path = Path(args.mask).expanduser() if args.mask else None
    try:
        provider, model_id = _choose_provider(args, settings)
        out_arg = Path(args.out) if args.out else None
        fmt = output.choose_format(out_arg, args.format)
        loaded = refs.load(ref_paths, mask_path, models.get_model(model_id))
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
                ref_sizes=loaded.sizes,
            )
        )
    except (ModelError, output.OutputError) as exc:
        raise UsageError(str(exc)) from exc
    p.request.refs = loaded.images
    p.request.mask = loaded.mask
    target = _fit_target(args, fmt)
    preview_size = args.preview_size or settings.preview_size
    _check_preview_size(preview_size)
    tier = args.token_tier or settings.token_tier

    _announce_plan(args, loaded, p, target)
    max_cost = args.max_cost if args.max_cost is not None else settings.max_cost
    if max_cost is not None and p.estimate_usd > max_cost:
        raise config.ConfigError(
            f"見込み費用 ${p.estimate_usd:.3f} が上限 ${max_cost:.3f} を超えるため止めました"
            "（品質・寸法・枚数を下げるか、--max-cost を上げてください）"
        )

    paths = output.resolve_paths(out_arg, fmt, args.n, settings.output_dir, prompt)
    output.check_overwrite(paths, args.force, not args.no_sidecar, not args.no_preview)
    job = runner.Job(
        prompt=prompt,
        plan=p,
        paths=paths,
        fmt=fmt,
        tier=tier,
        preview_size=None if args.no_preview else preview_size,
        sidecar=not args.no_sidecar,
        force=args.force,
        compression=args.compression,
        fit=args.fit,
        target=target,
        pad_color=args.pad_color,
        options=_sidecar_options(args, p, ref_paths, mask_path),
    )
    if args.dry_run:
        for record in runner.dry_run_records(job):
            print(json.dumps(record, ensure_ascii=False))
        return EXIT_OK

    _generate_and_write(args, settings, provider, job)
    return EXIT_OK


def _emit_dry_run(planned: list[batch.Planned], emit: Callable[[dict], None]) -> None:
    """Emit what ``batch --dry-run`` would do: one record per image, then the summary."""
    records = []
    for item in planned:
        if item.action == "skip":
            record = batch.skipped_record(item)
        else:
            record = {"id": item.entry.id, "status": "planned", "reason": item.reason}
            record |= runner.dry_run_records(item.job)[0]
            record |= {
                "provider": item.job.provider,
                "model": item.job.model,
                "estimate_usd": round(item.estimate_usd, 5),
                "refs": [str(r) for r in item.ref_paths],
            }
        records.append(record)
        emit(record)
    emit(batch.summary(records, planned, dry_run=True))


def cmd_batch(args: argparse.Namespace) -> int:
    if not 1 <= args.concurrency <= batch.MAX_CONCURRENCY:
        raise UsageError(f"--concurrency は 1〜{batch.MAX_CONCURRENCY} にしてください")
    settings = config.load_settings()
    preview_size = args.preview_size or settings.preview_size
    _check_preview_size(preview_size)
    try:
        spec = batch.load_spec(Path(args.spec).expanduser())
        planned = batch.plan_spec(
            spec,
            batch.RunSettings(
                settings=settings,
                tier=args.token_tier or settings.token_tier,
                preview_size=None if args.no_preview else preview_size,
                sidecar=not args.no_sidecar,
                force=args.force,
                only=args.only or [],
            ),
        )
    except batch.SpecError as exc:
        raise UsageError(str(exc)) from exc

    todo = [i for i in planned if i.action == "generate"]
    total = sum(i.estimate_usd for i in todo)
    for item in todo:
        for note in item.notes:
            eprint(f"{item.entry.id}: {note}")
    eprint(
        f"{len(planned)} 枚中 {len(todo)} 枚を生成し {len(planned) - len(todo)} 枚をスキップします"
        f"（見込み ${total:.3f}）"
    )
    max_cost = args.max_cost if args.max_cost is not None else settings.max_cost
    if max_cost is not None and total > max_cost:
        raise config.ConfigError(
            f"見込み費用の合計 ${total:.3f} が上限 ${max_cost:.3f} を超えるため止めました"
            "（--only で絞るか、品質・寸法を下げるか、--max-cost を上げてください）"
        )

    def emit(record: dict) -> None:
        print(
            _human_line(record) if args.human else json.dumps(record, ensure_ascii=False),
            flush=True,
        )

    if args.dry_run:
        _emit_dry_run(planned, emit)
        return EXIT_OK

    records = batch.execute(
        planned,
        make_client=_client_factory(args, settings),
        emit=emit,
        notify=eprint,
        version=tool_version(),
        concurrency=args.concurrency,
    )
    emit(batch.summary(records, planned, dry_run=False))
    return EXIT_ERROR if any(r.get("status") == "failed" for r in records) else EXIT_OK


# --- parser ------------------------------------------------------------------------------

AI_HELP_NOTES = """\
メモ（エージェント向け）:
- 出力: generate は書き出した画像ごとに 1 行の JSON（path・width・height・bytes・format・provider・
  model・cost_usd・tokens_estimate・preview・preview_tokens_estimate・sidecar、該当すれば read_size・
  read_warnings）を標準出力に出す。変換の通知・見込み費用・再試行・エラーは標準エラー。
- 画像そのものを Read しないで済むよう、結果の判断は JSON とサイドカー（<name>.json。プロンプト・
  全オプション・API への送信内容・使用量）で行う。
- 見た目を確かめるときは元画像ではなく縮小版 <name>.preview.jpg（透過があれば .webp。既定は長辺 768px、
  16:9 で約 450 トークン）を Read する。元画像は Claude 側で縮小されたうえで最大 4,784 トークン
  （tokens_estimate）を使う。read_warnings があれば読む前に確認する。
- tokens_estimate は Claude の式 ceil(w/28)×ceil(h/28) と段階ごとの自動縮小（--token-tier high: 長辺
  2576px・4784 tok、standard: 1568px・1568 tok）から API を呼ばずに出す推定値。
- inspect FILE... は既存の画像（スクリーンショットなど）の寸法・バイト数・推定トークン・read_warnings を
  出す。--preview で縮小版も作る。生成しないのでキーも設定も要らない。
- --fit crop|pad は --size に合わせる後処理（中央で切る / --pad-color の余白。既定は png・webp なら透明、
  jpeg なら白）。主に Gemini の固定寸法を --size に合わせるのに使う。
- 出力先: -o 省略時は git ルート基準の temp/imagegen/<プロンプトの英数字>-<日時>.png（output_dir で変更可）。
  -o の拡張子（.png / .jpg / .webp）から形式を決める。--format と食い違うとエラー。既存ファイルは --force
  が無ければ上書きしない。-n 2 以上は name-1.png, name-2.png。
- プロバイダ: 既定は openai（gpt-image-2.5-flare・quality medium）。--model から自動で決まる。
  `imagegen models` で一覧と概算単価。
- 寸法: --size WxH か、--aspect 16:9 と --resolution 1K|2K|4K。OpenAI は WxH を直接作る（16 の倍数・
  長辺 3840 以下・比 1:3〜3:1）。Gemini はアスペクト比 × 段階の固定寸法（16:9 の 1K は 1376x768）なので、
  --size は最も近い比と段階に変換し、何をしたかを標準エラーに出す（指定寸法に揃えるなら --fit）。
- Gemini で使えない指定はエラー: --background transparent（透過は openai の png/webp）、auto 以外の --quality。
  webp は変換して書き出す。-n は 1 枚ずつ並列に呼ぶ。
- 参照画像: generate --ref IMAGE（複数可）で編集元・画風や人物の見本を渡す。OpenAI は images/edits
  （最大 16 枚）、Gemini は入力に画像を足す（最大 14 枚）。--mask PNG は OpenAI だけ（編集する場所を透明に
  したアルファ付き PNG、1 枚目の --ref と同じ寸法）。Gemini は場所をプロンプトで指定する。入力の上限を
  超える画像は縮小して送り、標準エラーに出す。参照画像の入力費用も見込みに入る（概算）。
- batch SPEC.yaml: 共通の style（全プロンプトの先頭に付く）・defaults・images（id・prompt・out・個別の
  上書き）から複数枚を作る。out・refs・mask は仕様ファイルからの相対パス。style_ref: <id> はその画像を
  先に作り、残りの --ref に渡して画風を揃える（画像側で style_ref: false で外す）。見本は
  examples/batch.example.yaml。
- batch の再実行: out があり、サイドカーの指紋（プロンプト・モデル・オプション・参照画像の中身）が同じ画像は
  スキップする。1 枚だけ直すなら --only ID、全部なら --force。仕様で作っていない既存ファイルは --force
  が無ければ上書きしない。
- batch の出力: 画像ごとに 1 行の JSON（id・status＝generated / skipped / failed / planned・reason と
  generate と同じ項目）のあと、合計の 1 行（summary・枚数・cost_usd か estimate_usd・
  tokens_estimate_total・preview_tokens_estimate_total）。まず --dry-run で枚数と費用を確かめる。
  --max-cost は生成する画像の合計に効き、超えたら 1 枚も呼ばない。1 枚の失敗では止まらず終了コード 1。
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

    _add_generate_parser(sub)
    _add_batch_parser(sub)
    _add_inspect_parser(sub)
    return parser


def _add_generate_parser(sub: argparse._SubParsersAction) -> None:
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
    p_gen.add_argument(
        "--ref",
        action="append",
        metavar="IMAGE",
        help="参照画像（複数可）。編集元・画風や人物の見本として渡す。OpenAI は images/edits で送る",
    )
    p_gen.add_argument(
        "--mask",
        metavar="PNG",
        help="編集する場所を透明にしたアルファ付き PNG（OpenAI のみ。1 枚目の --ref と同じ寸法）",
    )
    p_gen.add_argument("--max-cost", type=float, help="見込み費用（USD）の上限。超えたら呼ばない")
    p_gen.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="1 リクエストの秒数（既定 180）"
    )
    p_gen.add_argument("--force", action="store_true", help="既存ファイルを上書きする")
    p_gen.add_argument("--no-sidecar", action="store_true", help="サイドカー JSON を書かない")
    p_gen.add_argument(
        "--fit",
        choices=postprocess.FIT_CHOICES,
        default="none",
        help="--size に合わせる: crop（中央で切る）/ pad（余白）/ none（既定。モデルの出力のまま）",
    )
    p_gen.add_argument(
        "--pad-color", metavar="COLOR", help="--fit pad の余白の色（CSS 色名・#hex・transparent）"
    )
    _add_token_options(p_gen, defaults_from_settings=True)
    p_gen.add_argument("--no-preview", action="store_true", help="目視用の縮小版を書かない")
    p_gen.add_argument("--human", action="store_true", help="JSON ではなく人向けの行で出す")
    p_gen.add_argument(
        "--dry-run",
        action="store_true",
        help="API を呼ばずに出力先・見込み費用・推定トークンだけを出す",
    )
    p_gen.set_defaults(func=cmd_generate)


def _add_batch_parser(sub: argparse._SubParsersAction) -> None:
    p_batch = sub.add_parser(
        "batch", help="YAML の仕様から複数枚をスタイルを揃えて作る（1 デッキ分など）"
    )
    p_batch.add_argument(
        "spec", metavar="SPEC.yaml", help="仕様ファイル（examples/batch.example.yaml）"
    )
    p_batch.add_argument(
        "--only", action="append", metavar="ID", help="この id だけ作り直す（複数可）"
    )
    p_batch.add_argument("--force", action="store_true", help="最新の画像も含めて全部作り直す")
    p_batch.add_argument(
        "--concurrency",
        type=int,
        default=batch.DEFAULT_CONCURRENCY,
        help=f"同時に呼ぶ数（既定 {batch.DEFAULT_CONCURRENCY}、最大 {batch.MAX_CONCURRENCY}）",
    )
    p_batch.add_argument(
        "--max-cost", type=float, help="見込み費用の合計（USD）の上限。超えたら 1 枚も呼ばない"
    )
    p_batch.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="1 リクエストの秒数（既定 180）"
    )
    p_batch.add_argument(
        "--no-sidecar",
        action="store_true",
        help="サイドカー JSON を書かない（スキップ判定もできなくなる）",
    )
    _add_token_options(p_batch, defaults_from_settings=True)
    p_batch.add_argument("--no-preview", action="store_true", help="目視用の縮小版を書かない")
    p_batch.add_argument("--human", action="store_true", help="JSON ではなく人向けの行で出す")
    p_batch.add_argument(
        "--dry-run",
        action="store_true",
        help="API を呼ばずに、作る / スキップする画像と見込み費用・推定トークンの合計だけを出す",
    )
    p_batch.set_defaults(func=cmd_batch)


def _add_inspect_parser(sub: argparse._SubParsersAction) -> None:
    p_ins = sub.add_parser(
        "inspect", help="既存の画像の寸法・バイト数・Claude が読むときの推定トークン（キー不要）"
    )
    p_ins.add_argument("files", nargs="+", metavar="FILE", help="画像ファイル")
    p_ins.add_argument("--preview", action="store_true", help="<name>.preview.jpg|webp も書く")
    _add_token_options(p_ins, defaults_from_settings=False)
    p_ins.add_argument("--force", action="store_true", help="既存の縮小版を上書きする")
    p_ins.add_argument("--human", action="store_true", help="JSON ではなく人向けの行で出す")
    p_ins.set_defaults(func=cmd_inspect)


def _add_token_options(p: argparse.ArgumentParser, *, defaults_from_settings: bool) -> None:
    # generate reads the settings (preview_size / token_tier) when these are omitted;
    # inspect works without any settings, so it has fixed defaults.
    p.add_argument(
        "--preview-size",
        type=int,
        default=None if defaults_from_settings else postprocess.DEFAULT_PREVIEW_SIZE,
        metavar="PX",
        help=f"縮小版の長辺（既定 {postprocess.DEFAULT_PREVIEW_SIZE}）",
    )
    p.add_argument(
        "--token-tier",
        choices=tuple(tokens.TIERS),
        default=None if defaults_from_settings else tokens.DEFAULT_TIER,
        help="推定に使う Claude の解像度の段階（既定 high＝Claude 4.7 以降）",
    )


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
