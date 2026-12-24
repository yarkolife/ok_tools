"""ffmpeg rendering pipeline: intro/main/outro + concat."""

from __future__ import annotations
from .presets import EncodePreset
from dataclasses import dataclass
from dataclasses import replace
from django.utils.translation import gettext as _
from media_files.utils import extract_video_metadata
from pathlib import Path
from tools.rendering.h264 import disa_mp4_args
from typing import List
from typing import Optional
from typing import Tuple
import logging
import math
import os
import shlex
import subprocess
import tempfile
import time


logger = logging.getLogger(__name__)

_DEFAULT_RENDER_TIMEOUT_SECONDS = 21600
_DEFAULT_RENDER_TIMEOUT_FACTOR = 3.0

# EBU R128 loudness normalization filter for TV broadcast standard.
# Target: -23 LUFS integrated, -1 dBTP true peak, 11 LU loudness range.
# Applied as a single-pass dynamic loudnorm during audio re-encoding.
# See: https://ffmpeg.org/ffmpeg-filters.html#loudnorm
LOUDNORM_FILTER = "loudnorm=I=-23:TP=-1:LRA=11"


class FfmpegError(RuntimeError):
    """Raised when ffmpeg execution fails."""


@dataclass(frozen=True)
class RenderArtifacts:
    """Paths produced by a render run."""

    output_mp4: str


def _get_env_int(name: str, default: int) -> int:
    """Read integer value from environment with safe fallback."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except (TypeError, ValueError):
        logger.warning("Invalid env %s=%r, using default %s", name, raw, default)
        return default


def _get_env_float(name: str, default: float) -> float:
    """Read float value from environment with safe fallback."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except (TypeError, ValueError):
        logger.warning("Invalid env %s=%r, using default %s", name, raw, default)
        return default


def _render_timeout(duration_seconds: Optional[float] = None) -> int:
    """Calculate render timeout from env and optional segment duration."""
    base_timeout = _get_env_int("OKTOOLS_RENDER_TIMEOUT_SECONDS", _DEFAULT_RENDER_TIMEOUT_SECONDS)
    factor = _get_env_float("OKTOOLS_RENDER_TIMEOUT_FACTOR", _DEFAULT_RENDER_TIMEOUT_FACTOR)

    if duration_seconds is None or duration_seconds <= 0:
        return base_timeout

    dynamic_timeout = int(math.ceil(duration_seconds * factor))
    return max(base_timeout, dynamic_timeout)


def _run(cmd: List[str], timeout: Optional[int] = None) -> None:
    """Run a subprocess and raise a detailed error on failure."""
    effective_timeout = int(timeout) if timeout is not None else _render_timeout()
    started_at = time.monotonic()
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=effective_timeout)
    elapsed = time.monotonic() - started_at
    logger.info(
        "Command finished: executable=%s timeout=%ss elapsed=%.1fs returncode=%s",
        cmd[0] if cmd else "unknown",
        effective_timeout,
        elapsed,
        result.returncode,
    )
    if result.returncode != 0:
        joined = " ".join(shlex.quote(c) for c in cmd)
        raise FfmpegError(
            _("ffmpeg failed (exit {code}). Command: {cmd}\n\nstderr:\n{stderr}").format(
                code=result.returncode,
                cmd=joined,
                stderr=(result.stderr or "").strip(),
            )
        )


def _has_audio(path: str) -> bool:
    md = extract_video_metadata(path, fast_mode=False)
    return bool(md.get("has_audio"))

def _duration_seconds(path: str) -> float:
    md = extract_video_metadata(path, fast_mode=False)
    dur = md.get("duration")
    if not dur:
        return 0.0
    return float(dur.total_seconds())


def _picture_seconds(path: str) -> float:
    """Length of the video stream; of the whole file if the stream does not tell."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration",
         "-of", "csv=p=0", path],
        capture_output=True, text=True, timeout=60)
    try:
        return float(result.stdout.split()[0].strip(","))
    except (IndexError, ValueError):
        return _duration_seconds(path)


def _source_fps(path: str) -> Optional[float]:
    """Return the source video framerate as a float, or None if undetectable."""
    md = extract_video_metadata(path, fast_mode=False)
    fps = md.get("fps")
    if fps is None:
        return None
    try:
        return float(fps)
    except (TypeError, ValueError):
        return None


def _source_is_vfr(path: str) -> bool:
    """
    Return True when the source video has variable frame rate (VFR).

    VFR is detected by comparing r_frame_rate (peak/nominal) with avg_frame_rate
    (actual average measured over the file).  When they differ by more than 5 %
    the stream is considered variable and the fps filter must be kept.
    """
    cmd = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=r_frame_rate,avg_frame_rate",
        "-of", "default=nw=1",
        path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            # On failure assume VFR to stay safe
            logger.warning("ffprobe VFR check failed for %s, assuming VFR", path)
            return True

        def _parse_rate(line: str) -> Optional[float]:
            line = line.strip()
            if "=" in line:
                line = line.split("=", 1)[1]
            if "/" in line:
                parts = line.split("/")
                try:
                    num, den = float(parts[0]), float(parts[1])
                    return num / den if den != 0 else None
                except (ValueError, IndexError):
                    return None
            try:
                return float(line)
            except ValueError:
                return None

        r_rate: Optional[float] = None
        avg_rate: Optional[float] = None
        for raw_line in result.stdout.splitlines():
            if raw_line.startswith("r_frame_rate="):
                r_rate = _parse_rate(raw_line)
            elif raw_line.startswith("avg_frame_rate="):
                avg_rate = _parse_rate(raw_line)

        if r_rate is None or avg_rate is None:
            return False

        return not math.isclose(r_rate, avg_rate, rel_tol=0.01, abs_tol=0.01)

    except subprocess.TimeoutExpired:
        logger.warning("ffprobe VFR check timed out for %s, assuming VFR", path)
        return True
    except Exception as exc:
        logger.warning("ffprobe VFR check error for %s: %s, assuming VFR", path, exc)
        return True


def _base_video_filters(
    p: EncodePreset,
    source_fps: Optional[float] = None,
    is_vfr: bool = False,
) -> str:
    """
    Build the base video filter chain for scale + letterbox + fps + pixel format.

    The fps filter is skipped when the source already matches the target framerate
    AND the stream is not variable frame rate (VFR).  This avoids expensive frame
    interpolation/dropping when it is not needed, reducing CPU load significantly.
    The output fps is still enforced via ``-r`` in the encode arguments.
    """
    skip_fps = (
        source_fps is not None
        and not is_vfr
        and abs(source_fps - p.fps) < 0.1
    )
    if skip_fps:
        logger.info(
            "Skipping fps filter: source fps %.2f matches target %d",
            source_fps,
            p.fps,
        )
        fps_filter = ""
    else:
        fps_filter = f"fps={p.fps},"

    return (
        "setpts=PTS-STARTPTS,"
        f"scale={p.width}:{p.height}:force_original_aspect_ratio=decrease,"
        f"pad={p.width}:{p.height}:(ow-iw)/2:(oh-ih)/2,"
        f"{fps_filter}format={p.pix_fmt}"
    )


def _encode_args(p: EncodePreset) -> List[str]:
    return [
        "-c:v",
        p.vcodec,
        "-preset",
        p.x264_preset,
        "-profile:v",
        p.x264_profile,
        "-level:v",
        "4.1",
        # No B-frames: their reorder delay makes ffmpeg delay the video with
        # an MP4 edit list, which CasparCG mishandles. The legacy files that
        # play fine have none. (See also _concat_ts_to_mp4.)
        "-bf",
        "0",
        "-pix_fmt",
        p.pix_fmt,
        "-b:v",
        f"{p.video_bitrate_k}k",
        "-maxrate",
        f"{p.video_bitrate_k}k",
        "-bufsize",
        f"{p.video_bitrate_k * 2}k",
        "-r",
        str(p.fps),
        "-c:a",
        p.acodec,
        "-b:a",
        f"{p.audio_bitrate_k}k",
        "-ar",
        str(p.audio_sample_rate),
        "-ac",
        str(p.audio_channels),
        "-af",
        LOUDNORM_FILTER,
    ]


def _stream_start_times(path: str) -> dict:
    """Return {"video": start, "audio": start} (seconds) of the first streams."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "stream=codec_type,start_time",
                "-of", "csv=p=0",
                path,
            ],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("ffprobe start_time failed for %s: %s", path, exc)
        return {}
    starts: dict = {}
    for line in (result.stdout or "").splitlines():
        parts = line.strip().split(",")
        if len(parts) < 2 or parts[0] in starts:
            continue
        try:
            starts[parts[0]] = float(parts[1])
        except ValueError:
            continue
    return starts


def _concat_ts_to_mp4(concat_input: str, out_path: str) -> None:
    """
    Remux concatenated MPEG-TS segments into an MP4 whose video starts at 0.

    The AAC encoder's priming samples (1024 = 21.3 ms at 48 kHz) are not
    marked as such in MPEG-TS, so the audio there starts that much before the
    video. A plain remux then delays the video by an MP4 edit list, which
    CasparCG mishandles. Shifting all timestamps back by the gap puts the
    video at 0 and the priming before 0, so the muxer trims it with an audio
    edit list, exactly as a direct MP4 encode does. Sync is unchanged.
    """
    first_segment = concat_input.removeprefix("concat:").split("|", 1)[0]
    starts = _stream_start_times(first_segment)
    gap = starts.get("video", 0.0) - starts.get("audio", starts.get("video", 0.0))

    cmd = ["ffmpeg", "-y", "-i", concat_input, "-c", "copy", "-bsf:a", "aac_adtstoasc"]
    if 0.0 < gap < 1.0:
        cmd.extend(["-output_ts_offset", f"{-gap:.6f}", "-avoid_negative_ts", "disabled"])
    cmd.append(out_path)
    _run(cmd)


@dataclass(frozen=True)
class TimedPicture:
    """A picture with transparency above the video for some seconds."""

    path: str
    x: int
    y: int
    start: float
    seconds: float
    fade: float = 0.0  # seconds to appear and to disappear
    rise: int = 0      # pixels it comes up while appearing
    slide: int = 0     # pixels it comes from the left


@dataclass(frozen=True)
class Blur:
    """Seconds in which the video itself is out of focus."""

    start: float
    seconds: float
    sigma: float


BLUR_STEPS = 10  # changes of the blur while it comes and goes, 0.04 s each


def _blur_filters(number: int, blur: Blur) -> str:
    """The filter is switched off outside of its time and costs nothing there."""
    name = f"gblur@blur{number}"
    end = blur.start + blur.seconds
    commands = []
    for step in range(1, BLUR_STEPS + 1):
        sigma = max(0.1, blur.sigma * step / BLUR_STEPS)
        for at in (blur.start + (step - 1) * 0.04, end - step * 0.04):
            commands.append((at, f"{at:.3f} {name} sigma {sigma:.2f}, {name} sigmaV {sigma:.2f}"))
    script = ";".join(command for _at, command in sorted(commands))
    return (f"sendcmd=c='{script}',"
            f"{name}=sigma=0.1:enable='between(t,{blur.start:.3f},{end:.3f})'")


def _picture_graph(base: str, encode: EncodePreset, pictures, blurs) -> Tuple[List[str], str]:
    """Inputs and filter graph that end with the video ``[picture]``."""
    chain = ",".join([base, *(_blur_filters(n, blur) for n, blur in enumerate(blurs))])
    inputs: List[str] = []
    steps = [f"[0:v:0]{chain}[v0]"]
    # Without the matrix ffmpeg converts with the one for SD and changes colours.
    matrix = "bt709" if encode.height >= 720 else "bt601"
    for number, picture in enumerate(pictures, start=1):
        inputs += ["-loop", "1", "-framerate", str(encode.fps), "-t", f"{picture.seconds:.3f}", "-i", picture.path]
        fades = ""
        if picture.fade:
            out = picture.seconds - picture.fade
            fades = (f",fade=t=in:st=0:d={picture.fade:.3f}:alpha=1"
                     f",fade=t=out:st={out:.3f}:d={picture.fade:.3f}:alpha=1")
        left = f"pow(1-min(1,max(0,t-{picture.start:.3f})/{max(picture.fade, 0.1):.3f}),2)"
        x = f"'{picture.x}-{picture.slide}*{left}'" if picture.slide else str(picture.x)
        y = f"'{picture.y}+{picture.rise}*{left}'" if picture.rise else str(picture.y)
        steps.append(
            f"[{number}:v]scale=out_color_matrix={matrix}:out_range=tv,format=yuva420p{fades},"
            f"setpts=PTS-STARTPTS+{picture.start:.3f}/TB[p{number}]")
        steps.append(f"[v{number - 1}][p{number}]overlay=x={x}:y={y}:eof_action=pass[v{number}]")
    steps.append(f"[v{len(pictures)}]format={encode.pix_fmt}[picture]")
    return inputs, ";".join(steps)


@dataclass(frozen=True)
class Piece:
    """A file that becomes a part of the finished video."""

    path: str
    pictures: tuple = ()
    blurs: tuple = ()
    sound: str = ""  # filters that repair the sound


def render_pieces(pieces: List[Piece], output_mp4: str, encode: EncodePreset) -> RenderArtifacts:
    """Encode the files one after the other into one video."""
    if len(pieces) == 1:
        piece = pieces[0]
        return render_plain_encode(
            main_video=piece.path, output_mp4=output_mp4, encode=encode, pictures=piece.pictures, blurs=piece.blurs,
            sound=piece.sound)
    out_path = Path(output_mp4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="oktools_render_") as folder:
        made = []
        for number, piece in enumerate(pieces):
            made.append(str(Path(folder) / f"{number}.ts"))
            render_plain_encode(main_video=piece.path, output_mp4=made[-1], encode=encode,
                                pictures=piece.pictures, blurs=piece.blurs, sound=piece.sound)
        _concat_ts_to_mp4("concat:" + "|".join(made), str(out_path))
    return RenderArtifacts(output_mp4=str(out_path))


def render_plain_encode(
    *,
    main_video: str,
    output_mp4: str,
    encode: EncodePreset,
    pictures=(),
    blurs=(),
    sound: str = "",
) -> RenderArtifacts:
    """
    Encode a video again in one pass, with pictures above it if any are given.

    The length and the sound are those of the source; ``sound`` are filters
    that repair it. The name ends with
    ``.ts`` for a piece that is joined with others.
    """
    out_path = Path(output_mp4)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    source_fps = _source_fps(main_video)
    is_vfr = _source_is_vfr(main_video)
    if is_vfr:
        logger.info("VFR detected for %s, keeping fps filter", main_video)

    base = _base_video_filters(encode, source_fps=source_fps, is_vfr=is_vfr)
    inputs, graph = _picture_graph(base, encode, pictures, blurs)
    cmd: List[str] = ["ffmpeg", "-y", "-i", main_video, *inputs]

    has_audio = _has_audio(main_video)
    if not has_audio:
        cmd.extend(["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate={encode.audio_sample_rate}"])
    cmd.extend(["-filter_complex", graph, "-map", "[picture]"])
    cmd.extend(["-map", "0:a?" if has_audio else f"{len(pictures) + 1}:a"])

    # Silence after the sound: "-shortest" must end the file with the picture,
    # not cut off the credits of a film whose sound ends earlier. The silence
    # needs an end of its own: with a slow picture endless silence runs so far
    # ahead that "-shortest" does not remove it any more.
    until = _picture_seconds(main_video)
    silence = f"apad=whole_dur={until + 0.2:.3f}" if until > 0 else "apad"
    repair = f"{sound}," if sound else ""
    cmd.extend(f"{repair}{arg},{silence}" if arg == LOUDNORM_FILTER else arg for arg in _encode_args(encode))
    if out_path.suffix == ".ts":
        cmd.extend(["-f", "mpegts"])
    else:
        cmd.extend(disa_mp4_args(encode.vcodec))
    cmd.extend(["-shortest", str(out_path)])
    _run(cmd, timeout=_render_timeout(_duration_seconds(main_video)))

    return RenderArtifacts(output_mp4=str(out_path))


def render_sample(main_video: str, output_mp4: str, encode: EncodePreset, start: float, seconds: float,
                  pictures=(), blurs=(), width: int = 960) -> None:
    """A small, quickly made piece of the video with the same pictures."""
    def moved(items):
        return [replace(item, start=max(0.0, item.start - start)) for item in items]

    base = _base_video_filters(
        encode, source_fps=_source_fps(main_video), is_vfr=_source_is_vfr(main_video))
    inputs, graph = _picture_graph(base, encode, moved(pictures), moved(blurs))
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", main_video, *inputs,
           "-filter_complex", f"{graph};[picture]scale={width}:-2[small]", "-map", "[small]", "-map", "0:a:0?",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-threads", "4", "-c:a", "aac", "-ac", "2",
           # Browsers take the matrix from the size; this piece is smaller than the video.
           *(("-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709")
             if encode.height >= 720 else ()),
           "-t", f"{seconds:.3f}", "-movflags", "+faststart", output_mp4]
    _run(cmd, timeout=90)


def grab_frame(main_video: str, encode: EncodePreset, second: float, width: int = 1280) -> bytes:
    """One frame as JPEG, in the shape the finished video has."""
    matrix = "bt709" if encode.height >= 720 else "bt601"
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, second):.3f}", "-i", main_video, "-frames:v", "1",
         "-vf", f"{_base_video_filters(encode, source_fps=encode.fps)},"
                f"scale={width}:-2:in_color_matrix={matrix}:out_range=pc,format=yuvj420p",
         "-q:v", "3", "-f", "mjpeg", "-"],
        capture_output=True, timeout=40)
    return result.stdout


def still_frames(main_video: str, encode: EncodePreset, start: float, seconds: float, folder: Path, rate: int,
                 width: int = 640) -> None:
    """Write small frames at equal distances into a folder, in the shape the finished video has."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", main_video,
         "-vf", f"{_base_video_filters(encode, source_fps=encode.fps)},fps={rate},"
                f"scale={width}:-2:out_range=pc,format=yuvj420p",
         "-threads", "4", "-q:v", "4", str(folder / "%04d.jpg")],
        capture_output=True, timeout=60)


def film_strip(main_video: str, encode: EncodePreset, start: float, seconds: float, frames: int = 15,
               width: int = 120) -> bytes:
    """Small frames at equal distances side by side, as JPEG."""
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", main_video,
         "-vf", f"{_base_video_filters(encode, source_fps=encode.fps)},fps={frames}/{seconds:.3f},"
                f"tpad=stop_mode=clone:stop=2,scale={width}:-2,tile={frames}x1",
         "-frames:v", "1", "-threads", "4", "-q:v", "5", "-f", "mjpeg", "-"],
        capture_output=True, timeout=60)
    return result.stdout
