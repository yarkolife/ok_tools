"""Preset loading and validation for video rendering (Tools module)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

from django.apps import apps
from django.conf import settings


class PresetError(ValueError):
    """Raised when a preset cannot be loaded or validated."""


@dataclass(frozen=True)
class EncodePreset:
    """Encoding preset (video+audio normalization)."""

    name: str
    width: int
    height: int
    fps: int
    vcodec: str = "libx264"
    acodec: str = "aac"
    video_bitrate_k: int = 9000
    audio_bitrate_k: int = 192
    audio_sample_rate: int = 48000
    audio_channels: int = 2
    pix_fmt: str = "yuv420p"
    x264_preset: str = "veryfast"
    x264_profile: str = "high"


def _preset_dir(kind: str) -> Path:
    """
    Return preset directory.

    NOTE: Preset assets (fonts/logo) currently live under `media_files/video_presets/`.
    We keep this path to avoid duplicating binary assets in the repo.
    """
    return Path(settings.BASE_DIR) / "media_files" / "video_presets" / kind


def _load_json(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise PresetError(f"Preset not found: {path}") from e
    except json.JSONDecodeError as e:
        raise PresetError(f"Invalid JSON preset: {path}: {e}") from e


def _require(obj: Dict[str, Any], key: str) -> Any:
    if key not in obj:
        raise PresetError(f"Missing required preset field: {key}")
    return obj[key]


def load_encode_preset(name: str) -> EncodePreset:
    """
    Load an encoding preset by name.

    First tries to load from database (tools.VideoEncodePreset model).
    If not found, falls back to JSON file in media_files/video_presets/encode.
    """
    try:
        VideoEncodePreset = apps.get_model("tools", "VideoEncodePreset")
        preset = VideoEncodePreset.objects.filter(name=name).first()
        if preset:
            return EncodePreset(
                name=preset.name,
                width=preset.width,
                height=preset.height,
                fps=preset.fps,
                vcodec=preset.vcodec,
                acodec=preset.acodec,
                video_bitrate_k=preset.video_bitrate_k,
                audio_bitrate_k=preset.audio_bitrate_k,
                audio_sample_rate=preset.audio_sample_rate,
                audio_channels=preset.audio_channels,
                pix_fmt=preset.pix_fmt,
                x264_preset=preset.x264_preset,
                x264_profile=preset.x264_profile,
            )
    except Exception:
        pass

    path = _preset_dir("encode") / f"{name}.json"
    data = _load_json(path)
    return EncodePreset(
        name=_require(data, "name"),
        width=int(_require(data, "width")),
        height=int(_require(data, "height")),
        fps=int(_require(data, "fps")),
        vcodec=str(data.get("vcodec", "libx264")),
        acodec=str(data.get("acodec", "aac")),
        video_bitrate_k=int(data.get("video_bitrate_k", 9000)),
        audio_bitrate_k=int(data.get("audio_bitrate_k", 192)),
        audio_sample_rate=int(data.get("audio_sample_rate", 48000)),
        audio_channels=int(data.get("audio_channels", 2)),
        pix_fmt=str(data.get("pix_fmt", "yuv420p")),
        x264_preset=str(data.get("x264_preset", "veryfast")),
        x264_profile=str(data.get("x264_profile", "high")),
    )


def list_encode_presets() -> List[Dict[str, str]]:
    """List all available encoding presets from media_files/video_presets/encode directory."""
    encode_dir = _preset_dir("encode")
    if not encode_dir.exists():
        return []

    presets: List[Dict[str, str]] = []
    for json_file in sorted(encode_dir.glob("*.json")):
        try:
            data = _load_json(json_file)
            preset_name = _require(data, "name")
            width = int(_require(data, "width"))
            height = int(_require(data, "height"))
            fps = int(_require(data, "fps"))
            video_bitrate_k = int(data.get("video_bitrate_k", 9000))

            display_name = f"{height}p ({video_bitrate_k}k)"
            description = f"{width}x{height}, {fps}fps"

            presets.append({"id": preset_name, "name": display_name, "description": description})
        except Exception:
            continue

    return presets
