"""Write what a provider returned: image files, previews, sidecars and the JSON records.

Shared by ``generate`` (one job) and ``batch`` (one job per spec entry), so both write the
same files and records.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from . import output, postprocess, tokens
from .plan import Plan
from .providers.base import GenerationResult


@dataclass
class Job:
    prompt: str
    plan: Plan
    paths: list[Path]
    fmt: str
    tier: str
    preview_size: int | None  # None: no preview
    sidecar: bool = True
    force: bool = False
    compression: int | None = None
    fit: str = "none"
    target: tuple[int, int] | None = None
    pad_color: str | None = None
    options: dict[str, Any] = field(default_factory=dict)  # recorded in the sidecar
    extra_sidecar: dict[str, Any] = field(default_factory=dict)

    @property
    def provider(self) -> str:
        return self.plan.provider

    @property
    def model(self) -> str:
        return self.plan.request.model


def write_preview(
    path: Path, img: Image.Image, max_edge: int, tier: str, force: bool
) -> dict[str, Any]:
    """Write ``<name>.preview.jpg|webp`` and return its fields for the JSON record."""
    data, pfmt, pw, ph = postprocess.make_preview(img, max_edge)
    transparent = pfmt == "webp"
    target = postprocess.preview_path(path, transparent)
    stale = postprocess.preview_path(path, not transparent)
    if not force and target.exists():
        raise output.OverwriteError(f"既にファイルがあります: {target}（上書きするなら --force）")
    output.write_bytes(target, data)
    if force and stale.exists():
        stale.unlink()  # an older preview of the other kind would be misleading
    return {
        "preview": str(target),
        "preview_size": f"{pw}x{ph}",
        "preview_tokens_estimate": tokens.estimate(pw, ph, tier).tokens,
    }


def dry_run_records(job: Job) -> list[dict[str, Any]]:
    fw, fh = job.target or job.plan.expected_size
    records = []
    for path in job.paths:
        record: dict[str, Any] = {"path": str(path), "dry_run": True, "width": fw, "height": fh}
        record |= output.token_fields(fw, fh, job.tier)
        if job.preview_size is not None:
            pw, ph = postprocess.preview_dims(fw, fh, job.preview_size)
            record["preview_tokens_estimate"] = tokens.estimate(pw, ph, job.tier).tokens
        records.append(record)
    return records


def write_results(
    job: Job,
    result: GenerationResult,
    notify: Callable[[str], None],
    version: str,
) -> list[dict[str, Any]]:
    if len(result.images) != len(job.paths):
        notify(f"警告: {len(job.paths)} 枚を頼みましたが {len(result.images)} 枚が返りました")
    per_image = (result.cost_usd / len(result.images)) if result.cost_usd is not None else None
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    p = job.plan
    records = []
    for i, (image, path) in enumerate(zip(result.images, job.paths, strict=False)):
        proc = postprocess.process(
            image.data,
            job.fmt,
            job.compression,
            fit_mode=job.fit,
            target=job.target,
            pad_color=job.pad_color,
        )
        data = proc.data
        width, height = proc.image.size
        if proc.fitted:
            notify(f"{path.name}: --fit {job.fit} で {width}x{height} に合わせました")
        elif proc.converted:
            notify(f"{path.name}: 受け取った {image.mime_type} を {job.fmt} で書き出しました")
        output.write_bytes(path, data)
        record: dict[str, Any] = {
            "path": str(path),
            "width": width,
            "height": height,
            "bytes": len(data),
            "format": job.fmt,
            "provider": job.provider,
            "model": job.model,
            "cost_usd": round(per_image, 5) if per_image is not None else None,
        }
        if p.requested_size:
            record["requested_size"] = "x".join(map(str, p.requested_size))
        record |= output.token_fields(
            width,
            height,
            job.tier,
            pil_format=postprocess.PIL_FORMAT[job.fmt],
            mode=proc.image.mode,
            size_bytes=len(data),
        )
        if job.preview_size is not None:
            record |= write_preview(path, proc.image, job.preview_size, job.tier, job.force)
        if job.sidecar:
            sidecar = {
                **record,
                "cost_basis": result.cost_basis,
                "prompt": job.prompt,
                "options": {**job.options, "index": i + 1},
                "request": result.request_body,
                "revised_prompt": image.revised_prompt,
                "model_text": image.text,
                "usage": result.usage,
                "created_at": created,
                "imagegen_version": version,
                **job.extra_sidecar,
            }
            record["sidecar"] = str(output.write_sidecar(path, sidecar))
        records.append(record)
    return records
