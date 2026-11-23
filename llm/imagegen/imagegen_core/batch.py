"""``imagegen batch``: generate a set of images (one slide deck) from a YAML spec.

Spec (see ``examples/batch.example.yaml`` and README "batch")::

    style: "Flat vector illustration, navy and coral palette, no text"   # optional
    style_ref: cover          # optional: this image's output is a --ref for the others
    defaults:                 # optional: any image option
      aspect: "16:9"
      quality: medium
    images:
      - id: cover
        prompt: "A lighthouse on a cliff at dawn"
        out: img/cover.png    # relative to the spec file
      - id: team
        prompt: "..."
        out: img/team.png
        quality: high         # per-image override

Rules:
- The prompt sent is ``style`` + blank line + ``prompt``.
- An image whose ``out`` exists with a sidecar carrying the same fingerprint (prompt,
  provider, model, options, and the bytes of every reference image) is skipped.
  ``--force`` regenerates everything, ``--only ID`` regenerates just those.
- An existing ``out`` that this spec did not make (no matching batch sidecar) is never
  overwritten without ``--force``.
- ``--max-cost`` applies to the sum of the images that would be generated.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, UnidentifiedImageError

from . import config, models, output, plan, postprocess, refs, runner
from .models import ModelError

TOP_KEYS = frozenset({"style", "style_ref", "defaults", "images"})
OPTION_KEYS = frozenset(
    {
        "provider",
        "model",
        "size",
        "aspect",
        "resolution",
        "quality",
        "format",
        "compression",
        "background",
        "fit",
        "pad_color",
        "params",
        "refs",
    }
)
IMAGE_KEYS = OPTION_KEYS | {"id", "prompt", "out", "mask", "style_ref"}
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
DEFAULT_CONCURRENCY = 3
MAX_CONCURRENCY = 8


class SpecError(ValueError):
    """The spec file is malformed (exit code 2)."""


@dataclass
class Entry:
    id: str
    prompt: str  # style + prompt, as sent
    out: Path
    options: dict[str, Any]  # merged defaults + overrides (without refs)
    refs: list[Path]
    mask: Path | None
    use_style_ref: bool


@dataclass
class Spec:
    path: Path
    style: str | None
    style_ref: str | None
    entries: list[Entry]

    def get(self, image_id: str) -> Entry:
        return next(e for e in self.entries if e.id == image_id)


# --- parsing ------------------------------------------------------------------------------


def _unknown(keys: set[str], allowed: frozenset[str], where: str) -> None:
    extra = sorted(keys - allowed)
    if extra:
        raise SpecError(
            f"{where}: 知らないキー {', '.join(extra)}（使えるのは {', '.join(sorted(allowed))}）"
        )


def _mapping(raw: Any, where: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: マッピングで書いてください")
    return {str(k): v for k, v in raw.items()}


def _text(value: Any, where: str) -> str:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise SpecError(f"{where}: 文字列で書いてください")
    text = str(value).strip()
    if not text:
        raise SpecError(f"{where}: 空です")
    return text


def _paths(value: Any, base: Path, where: str) -> list[Path]:
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list):
        raise SpecError(f"{where}: パスかパスのリストで書いてください")
    return [(base / _text(v, where)).resolve() for v in items]


def _check_options(opts: dict[str, Any], where: str) -> None:
    if "params" in opts and not isinstance(opts["params"], dict):
        raise SpecError(f"{where}.params: キーと値のマッピングで書いてください")
    if "compression" in opts and (
        isinstance(opts["compression"], bool) or not isinstance(opts["compression"], int)
    ):
        raise SpecError(f"{where}.compression: 0〜100 の整数で書いてください")
    for key in OPTION_KEYS - {"params", "compression", "refs"}:
        if key in opts and opts[key] is not None:
            opts[key] = _text(opts[key], f"{where}.{key}")


def parse_spec(data: Any, path: Path) -> Spec:
    if not isinstance(data, dict):
        raise SpecError(
            "仕様のトップレベルは images（と任意の style・style_ref・defaults）のマッピングです"
        )
    data = {str(k): v for k, v in data.items()}
    _unknown(set(data), TOP_KEYS, "トップレベル")
    base = path.parent
    style = _text(data["style"], "style") if data.get("style") is not None else None

    defaults = _mapping(data.get("defaults"), "defaults")
    _unknown(set(defaults), OPTION_KEYS, "defaults")
    _check_options(defaults, "defaults")
    default_refs = _paths(defaults.pop("refs"), base, "defaults.refs") if "refs" in defaults else []

    raw_images = data.get("images")
    if not isinstance(raw_images, list) or not raw_images:
        raise SpecError("images: 画像を 1 枚以上、リストで書いてください")
    entries: list[Entry] = []
    seen_ids: set[str] = set()
    seen_outs: dict[Path, str] = {}
    for i, raw in enumerate(raw_images, start=1):
        where = f"images[{i}]"
        item = _mapping(raw, where)
        _unknown(set(item), IMAGE_KEYS, where)
        image_id = _text(item.get("id", ""), f"{where}.id") if "id" in item else ""
        if not image_id:
            raise SpecError(f"{where}: id がありません")
        if not ID_RE.match(image_id):
            raise SpecError(f"{where}: id {image_id!r} は英数字と _ . - だけで書いてください")
        if image_id in seen_ids:
            raise SpecError(f"{where}: id {image_id!r} が重複しています")
        seen_ids.add(image_id)
        where = f"images[{i}]（{image_id}）"
        if "prompt" not in item:
            raise SpecError(f"{where}: prompt がありません")
        prompt = _text(item["prompt"], f"{where}.prompt")
        if "out" not in item:
            raise SpecError(f"{where}: out（仕様ファイルからの相対パス）がありません")
        out = (base / _text(item["out"], f"{where}.out")).resolve()
        overrides = {k: v for k, v in item.items() if k in OPTION_KEYS}
        _check_options(overrides, where)
        image_refs = (
            _paths(overrides.pop("refs"), base, f"{where}.refs")
            if "refs" in overrides
            else list(default_refs)
        )
        params = {**defaults.get("params", {}), **overrides.pop("params", {})}
        options = {**{k: v for k, v in defaults.items() if k != "params"}, **overrides}
        if params:
            options["params"] = params
        fmt = output.choose_format(out, options.get("format"))
        out = output.resolve_paths(out, fmt, 1, base, prompt)[0]
        if out in seen_outs:
            raise SpecError(f"{where}: out が {seen_outs[out]} と同じです: {out}")
        seen_outs[out] = image_id
        options["format"] = fmt
        mask = _paths(item["mask"], base, f"{where}.mask")[0] if item.get("mask") else None
        use_style_ref = item.get("style_ref", True)
        if not isinstance(use_style_ref, bool):
            raise SpecError(f"{where}.style_ref: true か false で書いてください")
        entries.append(
            Entry(
                id=image_id,
                prompt=f"{style}\n\n{prompt}" if style else prompt,
                out=out,
                options=options,
                refs=image_refs,
                mask=mask,
                use_style_ref=use_style_ref,
            )
        )

    style_ref = data.get("style_ref")
    if style_ref is not None:
        style_ref = _text(style_ref, "style_ref")
        if style_ref not in seen_ids:
            raise SpecError(f"style_ref: id {style_ref!r} の画像が images にありません")
    return Spec(path=path, style=style, style_ref=style_ref, entries=entries)


def load_spec(path: Path) -> Spec:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OSError(f"仕様ファイル {path} を読めません: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SpecError(f"仕様ファイル {path} を YAML として読めません: {exc}") from exc
    try:
        return parse_spec(data, path.resolve())
    except (ModelError, output.OutputError) as exc:
        raise SpecError(str(exc)) from exc


# --- planning -----------------------------------------------------------------------------


@dataclass
class Planned:
    entry: Entry
    job: runner.Job
    ref_paths: list[Path]  # including the style reference, in send order
    fingerprint: str
    action: str  # "generate" | "skip"
    reason: str
    estimate_usd: float
    depends_on: str | None = None  # id of the style reference this one waits for
    notes: list[str] = field(default_factory=list)


@dataclass
class RunSettings:
    settings: config.Settings
    tier: str
    preview_size: int | None
    sidecar: bool
    force: bool
    only: list[str]


def _file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise OSError(f"参照画像 {path} を読めません: {exc}") from exc


def _fingerprint(
    entry: Entry, provider: str, model: str, ref_keys: list[str], mask: str | None
) -> str:
    payload = {
        "prompt": entry.prompt,
        "provider": provider,
        "model": model,
        "options": entry.options,
        "refs": ref_keys,
        "mask": mask,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _choose_model(opts: dict[str, Any], settings: config.Settings) -> tuple[str, str]:
    model = opts.get("model")
    provider = opts.get("provider")
    if model:
        inferred = models.get_model(model).provider
        if provider and provider != inferred:
            raise ModelError(
                f"モデル {model} は {inferred} のモデルです（provider {provider} と合いません）"
            )
        return inferred, model
    provider = provider or settings.provider
    if provider not in config.PROVIDERS:
        raise ModelError(f"provider は {', '.join(config.PROVIDERS)} のどれか: {provider!r}")
    return provider, settings.model_for(provider)


def _existing_batch_sidecar(out: Path) -> dict[str, Any] | None:
    sidecar = output.sidecar_path(out)
    if not sidecar.is_file():
        return None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("batch"), dict) else None


def plan_spec(spec: Spec, rs: RunSettings) -> list[Planned]:
    """Validate every entry and decide generate / skip, before any API call."""
    unknown = [i for i in rs.only if i not in {e.id for e in spec.entries}]
    if unknown:
        raise SpecError(f"--only の id {', '.join(unknown)} が仕様にありません")
    order = list(spec.entries)
    if spec.style_ref:  # the style reference first: others hash its fingerprint
        order.sort(key=lambda e: e.id != spec.style_ref)
    planned: dict[str, Planned] = {}
    for entry in order:
        try:
            planned[entry.id] = _plan_entry(entry, spec, rs, planned)
        except (ModelError, output.OutputError) as exc:
            raise SpecError(f"{entry.id}: {exc}") from exc
    return [planned[e.id] for e in spec.entries]


def _plan_entry(entry: Entry, spec: Spec, rs: RunSettings, done: dict[str, Planned]) -> Planned:
    provider, model = _choose_model(entry.options, rs.settings)
    spec_model = models.get_model(model)
    o = entry.options
    style = None
    if spec.style_ref and entry.id != spec.style_ref and entry.use_style_ref:
        style = done[spec.style_ref]
    ref_paths = ([style.entry.out] if style else []) + entry.refs
    if len(ref_paths) > spec_model.max_refs:
        raise ModelError(
            f"{model} に渡せる参照画像は {spec_model.max_refs} 枚までです（style_ref を含め {len(ref_paths)} 枚）"
        )
    if entry.mask is not None and spec_model.provider != "openai":
        raise ModelError(
            "Gemini はマスク画像を受けません。mask を外し、編集する場所をプロンプトで指定してください"
        )
    if entry.mask is not None and not ref_paths:
        raise ModelError("mask には編集元の画像 refs が要ります")

    ref_keys = []
    ref_sizes = []
    for path in ref_paths:
        if style and path == style.entry.out:
            ref_keys.append(f"style_ref:{style.fingerprint}")
            ref_sizes.append(style.job.target or style.job.plan.expected_size)
            continue
        if not path.is_file():
            raise OSError(f"{entry.id}: 参照画像がありません: {path}")
        ref_keys.append(_file_hash(path))
        try:
            with Image.open(path) as img:
                ref_sizes.append(img.size)
        except (UnidentifiedImageError, OSError) as exc:
            raise OSError(f"{entry.id}: 参照画像 {path} を画像として読めません: {exc}") from exc
    mask_key = _file_hash(entry.mask) if entry.mask else None

    p = plan.build_plan(
        plan.Options(
            prompt=entry.prompt,
            provider=provider,
            model=model,
            format=o["format"],
            n=1,
            quality=o.get("quality"),
            default_quality=rs.settings.quality,
            compression=o.get("compression"),
            background=o.get("background"),
            size=o.get("size"),
            aspect=o.get("aspect"),
            resolution=o.get("resolution"),
            params=[
                f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in o.get("params", {}).items()
            ],
            ref_sizes=ref_sizes,
        )
    )
    fit = o.get("fit") or "none"
    pad_color = o.get("pad_color")
    target = _fit_target(fit, pad_color, o.get("size"), o["format"])
    fingerprint = _fingerprint(entry, provider, model, ref_keys, mask_key)

    action, reason = _decide(entry, rs, fingerprint, style)

    job = runner.Job(
        prompt=entry.prompt,
        plan=p,
        paths=[entry.out],
        fmt=o["format"],
        tier=rs.tier,
        preview_size=rs.preview_size,
        sidecar=rs.sidecar,
        force=True,  # a batch owns its outputs (foreign files were refused above)
        compression=o.get("compression"),
        fit=fit,
        target=target,
        pad_color=pad_color,
        options={
            "quality": p.request.quality,
            "size": o.get("size"),
            "aspect": p.request.aspect or o.get("aspect"),
            "resolution": p.request.image_size or o.get("resolution"),
            "background": o.get("background"),
            "compression": o.get("compression"),
            "fit": fit,
            "pad_color": pad_color,
            "n": 1,
            "params": p.request.params,
            "refs": [str(r) for r in ref_paths],
            "mask": str(entry.mask) if entry.mask else None,
        },
        extra_sidecar={
            "batch": {"spec": str(spec.path), "id": entry.id, "fingerprint": fingerprint}
        },
    )
    return Planned(
        entry=entry,
        job=job,
        ref_paths=ref_paths,
        fingerprint=fingerprint,
        action=action,
        reason=reason,
        estimate_usd=p.estimate_usd if action == "generate" else 0.0,
        depends_on=style.entry.id if style else None,
        notes=list(p.notes),
    )


def _decide(
    entry: Entry, rs: RunSettings, fingerprint: str, style: Planned | None
) -> tuple[str, str]:
    """("generate" | "skip", reason). Refuses to overwrite a file this spec did not make."""
    exists = entry.out.exists()
    if rs.force:
        return "generate", "--force"
    if rs.only:
        if entry.id not in rs.only:
            return "skip", "--only の対象外" if exists else "--only の対象外（未生成）"
        action, reason = "generate", "--only"
    elif not exists:
        return "generate", "new"
    elif style is not None and style.action == "generate":
        action, reason = "generate", "style_ref を作り直すため"
    else:
        sidecar = _existing_batch_sidecar(entry.out)
        if sidecar is not None and sidecar["batch"].get("fingerprint") == fingerprint:
            return "skip", "up-to-date"
        action, reason = "generate", "仕様が変わったため"
    if exists and _existing_batch_sidecar(entry.out) is None:
        raise output.OverwriteError(
            f"{entry.id}: {entry.out} は既にあり、imagegen batch が作ったものではありません"
            "（上書きするなら --force）"
        )
    return action, reason


def _fit_target(
    fit: str, pad_color: str | None, size: str | None, fmt: str
) -> tuple[int, int] | None:
    if fit not in postprocess.FIT_CHOICES:
        raise ModelError(f"fit は {', '.join(postprocess.FIT_CHOICES)} のどれか: {fit!r}")
    if pad_color is not None and fit != "pad":
        raise ModelError("pad_color は fit: pad のときだけ使えます")
    if fit == "none":
        return None
    if not size:
        raise ModelError(f"fit: {fit} には合わせる寸法 size: WxH が要ります")
    try:
        postprocess.parse_color(pad_color, fmt)
    except postprocess.PostprocessError as exc:
        raise ModelError(str(exc)) from exc
    return models.parse_size(size)


# --- execution ----------------------------------------------------------------------------


def skipped_record(item: Planned) -> dict[str, Any]:
    record: dict[str, Any] = {"id": item.entry.id, "status": "skipped", "reason": item.reason}
    record["path"] = str(item.entry.out)
    sidecar = _existing_batch_sidecar(item.entry.out)
    if sidecar:
        for key in (
            "width",
            "height",
            "bytes",
            "format",
            "provider",
            "model",
            "tokens_estimate",
            "token_tier",
            "read_size",
            "read_warnings",
            "preview",
            "preview_size",
            "preview_tokens_estimate",
        ):
            if key in sidecar:
                record[key] = sidecar[key]
        record["sidecar"] = str(output.sidecar_path(item.entry.out))
    return record


def execute(
    items: list[Planned],
    *,
    make_client: Callable[[str], Any],
    emit: Callable[[dict[str, Any]], None],
    notify: Callable[[str], None],
    version: str,
    concurrency: int,
) -> list[dict[str, Any]]:
    """Generate the planned images (style reference first) and emit one record per image."""
    lock = threading.Lock()
    clients: dict[str, Any] = {}
    failed: set[str] = set()
    records: list[dict[str, Any]] = []

    def say(record: dict[str, Any]) -> None:
        with lock:
            records.append(record)
            emit(record)

    def client_for(provider: str) -> Any:
        with lock:
            if provider not in clients:
                clients[provider] = make_client(provider)
            return clients[provider]

    def run_one(item: Planned) -> None:
        image_id = item.entry.id
        if item.depends_on and item.depends_on in failed:
            failed.add(image_id)
            say(
                {
                    "id": image_id,
                    "status": "failed",
                    "path": str(item.entry.out),
                    "error": f"style_ref {item.depends_on} の生成に失敗したため作りませんでした",
                }
            )
            return
        try:
            spec_model = models.get_model(item.job.model)
            loaded = refs.load(item.ref_paths, item.entry.mask, spec_model)
            for note in loaded.notes:
                notify(f"{image_id}: {note}")
            item.job.plan.request.refs = loaded.images
            item.job.plan.request.mask = loaded.mask
            result = client_for(item.job.provider).generate(item.job.plan.request)
            for record in runner.write_results(
                item.job, result, lambda m: notify(f"{image_id}: {m}"), version
            ):
                say({"id": image_id, "status": "generated", **record})
        except Exception as exc:  # noqa: BLE001 - report per image and continue
            failed.add(image_id)
            say(
                {"id": image_id, "status": "failed", "path": str(item.entry.out), "error": str(exc)}
            )

    try:
        for item in items:
            if item.action == "skip":
                say(skipped_record(item))
        todo = [i for i in items if i.action == "generate"]
        first = [i for i in todo if any(j.depends_on == i.entry.id for j in todo)]
        rest = [i for i in todo if i not in first]
        for item in first:
            notify(f"{item.entry.id}: style_ref なので先に作ります")
            run_one(item)
        if rest:
            with ThreadPoolExecutor(max_workers=max(1, min(concurrency, len(rest)))) as pool:
                list(pool.map(run_one, rest))
    finally:
        for client in clients.values():
            client.close()
    return records


def summary(records: list[dict[str, Any]], planned: list[Planned], dry_run: bool) -> dict[str, Any]:
    status = [r.get("status") for r in records]
    out: dict[str, Any] = {
        "summary": True,
        "images": len(planned),
        "generated": status.count("generated"),
        "skipped": status.count("skipped"),
        "failed": status.count("failed"),
    }
    if dry_run:
        out["planned"] = status.count("planned")
        out["estimate_usd"] = round(sum(p.estimate_usd for p in planned), 5)
    else:
        costs = [r["cost_usd"] for r in records if r.get("cost_usd") is not None]
        out["cost_usd"] = round(sum(costs), 5)
    out["tokens_estimate_total"] = sum(r.get("tokens_estimate", 0) for r in records)
    out["preview_tokens_estimate_total"] = sum(r.get("preview_tokens_estimate", 0) for r in records)
    return out
