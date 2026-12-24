"""Tests for the encoding options."""

from media_files.rendering.ffmpeg import _encode_args
from tools.rendering.presets import load_encode_preset


def test_encode_args_force_h264_level_4_1():
    encode = load_encode_preset("1080p25_9000k")

    args = _encode_args(encode)

    assert args[args.index("-level:v") + 1] == "4.1"


def test_encode_args_disable_b_frames():
    """B-frames make ffmpeg write an MP4 edit list that CasparCG mishandles."""
    encode = load_encode_preset("1080p25_9000k")

    args = _encode_args(encode)

    assert args[args.index("-bf") + 1] == "0"
