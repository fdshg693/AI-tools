"""azspeech: Azure AI Speech CLI (voices / say / dialogue / config).

stdout carries only the result (the written file's absolute path, the voice table/JSON,
or the SSML for ``--print-ssml`` / ``dialogue --dry-run``); progress, estimates and errors go to stderr.
Exit codes: 0 ok, 1 runtime error (settings, API, file), 2 usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import tomllib
from pathlib import Path

from azspeech_core import concat, config, dialogue, output, script, ssml, voices
from azspeech_core.client import SpeechApiError, SpeechClient

TOOL_ROOT = Path(__file__).resolve().parent
DEFAULT_VOICE = "ja-JP-NanamiNeural"
MAX_MINUTES = 10.0
# Above this rough estimate, `say` fetches the voice list once to use the voice's WordsPerMinute.
REFINE_MINUTES = 7.0

EXIT_OK, EXIT_ERROR, EXIT_USAGE = 0, 1, 2


def tool_version() -> str:
    manifest = TOOL_ROOT / "pyproject.toml"
    if manifest.is_file():
        return str(tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]["version"])
    from importlib.metadata import version

    return version("azspeech")


def eprint(message: str) -> None:
    print(message, file=sys.stderr)


def make_client(settings: config.Settings) -> SpeechClient:
    return SpeechClient(
        key=settings.key,
        region=settings.region,
        user_agent=f"azspeech/{tool_version()}",
        on_retry=lambda m: eprint(f"azspeech: {m}"),
    )


# --- subcommands -------------------------------------------------------------------------


def cmd_config(_: argparse.Namespace) -> int:
    print("\n".join(config.describe()))
    return EXIT_OK


def cmd_voices(args: argparse.Namespace) -> int:
    settings = config.load_settings()
    with make_client(settings) as client:
        listed = client.list_voices()
    selected = voices.filter_voices(
        listed,
        locale=args.locale,
        gender=args.gender,
        kind=args.type,
        with_styles=args.with_styles,
        name=args.name,
    )
    if args.json:
        print(json.dumps(selected, ensure_ascii=False, indent=2))
    else:
        print(voices.format_table(selected))
    eprint(f"azspeech: {len(selected)} / {len(listed)} 声（{settings.region}）")
    return EXIT_OK


def _read_text(args: argparse.Namespace) -> str:
    if args.text is not None and args.text != "-":
        return args.text
    if args.text is None and sys.stdin.isatty():
        raise UsageError(
            "読み上げるテキストを引数か標準入力で渡すか、--ssml <file> を指定してください"
        )
    return sys.stdin.read()


def _check_length(
    text: str, voice: str, rate: str | None, settings: config.Settings | None
) -> None:
    locale = ssml.locale_from_voice(voice)
    factor = ssml.rate_factor(rate)
    minutes = ssml.estimate_minutes(text, locale, None) / factor
    if minutes > REFINE_MINUTES and settings is not None:
        with make_client(settings) as client:
            info = voices.find_voice(client.list_voices(), voice)
        minutes = ssml.estimate_minutes(text, locale, voices.words_per_minute(info)) / factor
    if minutes > MAX_MINUTES:
        eprint(
            f"azspeech: 警告: 音声が約 {minutes:.1f} 分になる見込みです。"
            f"1 回の合成は {MAX_MINUTES:.0f} 分までで、超えた分は切り捨てられます。テキストを分けてください。"
        )


_SSML_VOICE_RE = re.compile(r"<voice\b[^>]*\bname\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)


def _document_from_file(args: argparse.Namespace) -> tuple[str, str]:
    """Read the ``--ssml`` file as is; return (document, voice named in it)."""
    conflicting = [
        flag
        for flag, value in (
            ("TEXT", args.text),
            ("--voice", args.voice),
            ("--rate", args.rate),
            ("--pitch", args.pitch),
            ("--style", args.style),
            ("--style-degree", args.style_degree),
        )
        if value is not None
    ]
    if conflicting:
        raise UsageError(
            f"--ssml と {', '.join(conflicting)} は同時に使えません（SSML の中に書く）"
        )
    try:
        document = Path(args.ssml).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise config.ConfigError(f"SSML ファイル {args.ssml} を読めません: {exc}") from exc
    found = _SSML_VOICE_RE.search(document)
    voice = found.group(1) if found else DEFAULT_VOICE
    return document, voice


def _document_from_text(args: argparse.Namespace) -> tuple[str, str, str]:
    """Build SSML from the text and voice options; return (document, spoken text, voice)."""
    voice = args.voice or DEFAULT_VOICE
    spoken = _read_text(args).strip()
    if not spoken:
        raise UsageError("読み上げるテキストが空です")
    try:
        document = ssml.build_ssml(
            spoken,
            voice,
            rate=args.rate,
            pitch=args.pitch,
            style=args.style,
            style_degree=args.style_degree,
        )
    except ssml.SsmlOptionError as exc:
        raise UsageError(str(exc)) from exc
    return document, spoken, voice


def cmd_say(args: argparse.Namespace) -> int:
    if args.ssml is not None:
        document, voice = _document_from_file(args)
        spoken, rate = document, None
    else:
        document, spoken, voice = _document_from_text(args)
        rate = args.rate

    billable = ssml.billable_characters(document)
    if args.print_ssml:
        print(document)
        eprint(f"azspeech: 課金文字数の概算 {billable}（漢字は 1 字 2 文字）")
        return EXIT_OK

    settings = config.load_settings()
    out_arg = Path(args.output) if args.output else None
    try:
        output_format, extension = output.choose_format(out_arg, args.format)
    except output.OutputError as exc:
        raise UsageError(str(exc)) from exc
    # a voice name without a locale: Azure will report it
    with contextlib.suppress(ssml.SsmlOptionError):
        _check_length(spoken, voice, rate, settings)

    path = output.resolve_output_path(out_arg, extension, settings.output_dir, "say")
    eprint(f"azspeech: {voice} で合成します（課金文字数の概算 {billable}、漢字は 1 字 2 文字）")
    with make_client(settings) as client:
        audio = client.synthesize(document, output_format)
    output.write_audio(path, audio)
    print(path)
    return EXIT_OK


def _read_script(source: str) -> script.Script:
    if source == "-":
        text, name = sys.stdin.read(), "標準入力の台本"
    else:
        try:
            text = Path(source).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise config.ConfigError(f"台本 {source} を読めません: {exc}") from exc
        name = source
    try:
        return script.load_script(text, name)
    except script.ScriptError as exc:
        raise UsageError(f"{name}: {exc}") from exc


def _settings_for_dialogue(dry_run: bool) -> config.Settings | None:
    """Settings, or None for a ``--dry-run`` without them."""
    try:
        return config.load_settings()
    except config.ConfigError:
        if not dry_run:
            raise
        eprint(
            "azspeech: 設定（キー・リージョン）が無いので、声の存在とスタイルの確認を省きます"
            "（長さは言語ごとの既定の速さで概算）"
        )
        return None


def _cast_speeds(
    parsed: script.Script, settings: config.Settings, source: str
) -> dict[str, float | None]:
    """Check the cast against the region's voices; return each voice's words per minute."""
    with make_client(settings) as client:
        listed = client.list_voices()
    try:
        script.check_voices(parsed, listed)
    except script.ScriptError as exc:
        raise UsageError(f"{source}: {exc}") from exc
    return {
        member.voice: voices.words_per_minute(voices.find_voice(listed, member.voice))
        for member in parsed.cast.values()
    }


def _synthesize_dialogue(
    args: argparse.Namespace, settings: config.Settings, documents: list[str], summary: str
) -> Path:
    """Synthesize each request, join the audio into one file and return its path."""
    out_arg = Path(args.output) if args.output else None
    try:
        output_format, extension = output.choose_format(out_arg, args.format)
    except output.OutputError as exc:
        raise UsageError(str(exc)) from exc
    if len(documents) > 1 and extension not in concat.CONCAT_EXTENSIONS:
        raise UsageError(
            f"この台本は {len(documents)} リクエストに分かれるため、つなげる .mp3 か .wav で出力してください"
            f"（指定された形式の拡張子: {extension}）"
        )
    path = output.resolve_output_path(out_arg, extension, settings.output_dir, "dialogue")
    eprint(f"azspeech: 合成します: {summary}")
    pieces = []
    with make_client(settings) as client:
        for i, document in enumerate(documents, start=1):
            if len(documents) > 1:
                eprint(f"azspeech: リクエスト {i}/{len(documents)}")
            pieces.append(client.synthesize(document, output_format))
    try:
        audio = concat.concat_audio(pieces, extension)
    except concat.ConcatError as exc:
        raise config.ConfigError(str(exc)) from exc
    output.write_audio(path, audio)
    return path


def cmd_dialogue(args: argparse.Namespace) -> int:
    parsed = _read_script(args.script)
    settings = _settings_for_dialogue(args.dry_run)
    wpm_by_voice = {} if settings is None else _cast_speeds(parsed, settings, args.script)

    try:
        chunks = dialogue.plan_chunks(parsed, lambda v: wpm_by_voice.get(v))
    except dialogue.DialogueError as exc:
        raise UsageError(f"{args.script}: {exc}") from exc
    documents = [chunk.to_ssml(parsed.lang) for chunk in chunks]
    billable = sum(ssml.billable_characters(d) for d in documents)
    minutes = sum(chunk.minutes for chunk in chunks)
    summary = (
        f"{len(parsed.lines)} 行・{len(chunks)} リクエスト・約 {minutes:.1f} 分"
        f"（課金文字数の概算 {billable}、漢字は 1 字 2 文字）"
    )

    if args.dry_run:
        for i, (chunk, document) in enumerate(zip(chunks, documents, strict=False), start=1):
            first, last = chunk.lines[0].number, chunk.lines[-1].number
            print(
                f"<!-- request {i}/{len(chunks)}: lines {first}-{last}, "
                f"<voice> {len(chunk.groups)}, 約 {chunk.minutes:.1f} 分 -->"
            )
            print(document)
        eprint(f"azspeech: {summary}")
        return EXIT_OK

    assert settings is not None
    path = _synthesize_dialogue(args, settings, documents, summary)
    print(path)
    return EXIT_OK


# --- parser ------------------------------------------------------------------------------


class UsageError(ValueError):
    pass


AI_HELP_NOTES = f"""\
メモ（エージェント向け）:
- 出力: 成功時は書き出した音声ファイルの絶対パスだけを標準出力に出す。概算・再試行・エラーは標準エラー。
- 出力先: -o 省略時は git ルート基準の temp/azspeech/say-<日時>.mp3（output_dir で変更可）。
  拡張子 .mp3 / .wav から形式を決める。ほかの形式は --format に Azure の形式名を渡す。
- 声: 既定は {DEFAULT_VOICE}。`azspeech voices --locale ja-JP` で一覧。スタイルは --with-styles で絞る
  （ja-JP でスタイル付きは NanamiNeural の chat / cheerful / customerservice だけ）。
- HD 音声（名前に :DragonHD を含む）は --style / --rate / --pitch を受け付けない（エラーにする）。
- 1 回の合成は 10 分まで（超えた分は切り捨て）。長い文章は分けて合成する。
- 対話は `azspeech dialogue <台本.yaml>`。台本は cast（話者名 → 声。voice・style・style_degree・rate・pitch）、
  任意の defaults（pause: 2 行目以降の前の間合い）、lines（「話者名: セリフ」か speaker/text、行ごとに
  style・rate・pitch・pause で上書き。null で cast の値を消す）。SSML は書かない（CLI がエスケープする）。
  見本は tools/azspeech/examples/dialogue.example.yaml。
- dialogue は声の一覧と照合し、存在しない声・その声に無いスタイルは合成前にエラー。HD 音声の話者に
  style・rate・pitch を付けてもエラー。長い台本は行の境界で自動的に分けて合成し、1 ファイルにつなぐ
  （分かれるときの出力は .mp3 か .wav だけ）。1 行が約 8 分を超えたらエラーなので行を分ける。
- `dialogue --dry-run` は合成せず、リクエストごとの SSML と行数・リクエスト数・分数・課金文字数の概算を出す
  （設定が無くても動くが、そのときは声の照合を省く）。
- 課金は合成した文字数（マークアップ込み、漢字は 1 字 2 文字）。API を呼ばずに SSML と概算を見るなら --print-ssml。
- キーとリージョンは環境変数かグローバル設定から読む。確認は `azspeech config`（キーの値は出さない）。
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="azspeech",
        description="Azure AI Speech の CLI。声の一覧と、テキスト・SSML・対話台本の音声ファイル化",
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

    p_voices = sub.add_parser("voices", help="使える声の一覧を表示する")
    p_voices.add_argument("--locale", help="ロケール（ja-JP）か言語（ja）で絞る")
    p_voices.add_argument("--gender", choices=["female", "male", "neutral"], type=str.lower)
    p_voices.add_argument("--type", choices=["neural", "hd"], help="標準（neural）か HD 音声か")
    p_voices.add_argument(
        "--with-styles", action="store_true", help="スタイル（express-as）を持つ声だけ"
    )
    p_voices.add_argument("--name", help="ShortName の部分一致")
    p_voices.add_argument("--json", action="store_true", help="API の項目をそのまま JSON で出す")
    p_voices.set_defaults(func=cmd_voices)

    p_say = sub.add_parser("say", help="1 話者のテキスト、または SSML ファイルを音声ファイルにする")
    p_say.add_argument("text", nargs="?", help="読み上げるテキスト。省略か - で標準入力から読む")
    p_say.add_argument("--ssml", metavar="FILE", help="SSML ファイルをそのまま合成する")
    p_say.add_argument("--voice", help=f"声の ShortName（既定: {DEFAULT_VOICE}）")
    p_say.add_argument("--rate", help="話す速さ（例: +10%%、-20%%、1.2、slow）")
    p_say.add_argument("--pitch", help="声の高さ（例: +5%%、-2st、+50Hz、high）")
    p_say.add_argument("--style", help="話し方のスタイル（例: cheerful。声が対応するものだけ）")
    p_say.add_argument("--style-degree", type=float, help="スタイルの強さ 0.01〜2")
    p_say.add_argument(
        "-o", "--output", help="出力ファイル（.mp3 / .wav）。省略時は output_dir に作る"
    )
    p_say.add_argument("--format", help="Azure の出力形式名（例: riff-48khz-16bit-mono-pcm）")
    p_say.add_argument(
        "--print-ssml", action="store_true", help="合成せずに SSML と課金文字数の概算を出す"
    )
    p_say.set_defaults(func=cmd_say)

    p_dialogue = sub.add_parser(
        "dialogue", help="YAML の対話台本（話者ごとに声を割り当てる）を 1 本の音声ファイルにする"
    )
    p_dialogue.add_argument("script", help="台本の YAML ファイル。- で標準入力から読む")
    p_dialogue.add_argument(
        "-o", "--output", help="出力ファイル（.mp3 / .wav）。省略時は output_dir に作る"
    )
    p_dialogue.add_argument(
        "--format", help="Azure の出力形式名（分割が要る台本は mp3 / wav のみ）"
    )
    p_dialogue.add_argument(
        "--dry-run",
        action="store_true",
        help="合成せずに、リクエストごとの SSML と課金文字数・長さの概算を出す",
    )
    p_dialogue.set_defaults(func=cmd_dialogue)
    return parser


def print_ai_help(parser: argparse.ArgumentParser) -> None:
    print(parser.format_help().rstrip())
    sub_action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    for name, sub in sub_action.choices.items():
        print(f"\n## azspeech {name}\n")
        print(sub.format_help().rstrip())
    print()
    print(AI_HELP_NOTES.rstrip())


def main(argv: list[str] | None = None) -> int:
    args_list = sys.argv[1:] if argv is None else argv
    if args_list == ["--version"]:
        print(f"azspeech {tool_version()}")
        return EXIT_OK
    parser = build_parser()
    args = parser.parse_args(args_list)
    if args.version:
        print(f"azspeech {tool_version()}")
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
        eprint(f"azspeech: エラー: {exc}")
        return EXIT_USAGE
    except (config.ConfigError, SpeechApiError, OSError) as exc:
        eprint(f"azspeech: エラー: {exc}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
