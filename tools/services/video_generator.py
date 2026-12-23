"""Video generator service for slideshow creation."""

from PIL import Image
from dataclasses import dataclass
from django.conf import settings
from pathlib import Path
from tools.models import SlideshowProject
from tools.models import ToolsConfig
from tools.rendering.h264 import disa_mp4_args
from tools.services import slideshow_design as design
from tools.services.slideshow_timeline import Timeline
from tools.services.slideshow_timeline import timeline_of
from tools.utils import resolve_tools_file_path
from typing import Callable
from typing import List
from typing import Optional
import logging
import os
import random
import re
import shutil
import subprocess
import tempfile
import uuid


logger = logging.getLogger("django")


_FFMPEG_VALIDATE_TIMEOUT_SECONDS = 10
_FFMPEG_VALIDATE_RETRY_TIMEOUT_SECONDS = 30

# H.264 level, largest frame and rate in macroblocks (ITU-T H.264, table A-1).
_H264_LEVELS = (
    ("4.1", 8192, 245760),
    ("4.2", 8704, 522240),
    ("5.1", 36864, 983040),
    ("5.2", 36864, 2073600),
)
_DEFAULT_BITRATE_KBIT = 5000
_BITRATE_BY_LEVEL = {"4.1": 5000, "4.2": 8000, "5.1": 20000, "5.2": 30000}

# The sample made from a chosen slide on.
PREVIEW_SECONDS = 15.0
PREVIEW_HEIGHT = 360


class VideoGeneratorError(Exception):
    """Exception raised by VideoGenerator."""
    pass


@dataclass(frozen=True)
class Source:
    """What ffmpeg needs to show one slide."""

    path: Path
    is_still: bool = False         # a finished frame, see VideoGenerator.prepare_design
    background: str = 'black'      # behind a video: blur, black, color or crop
    color: str = '#000000'
    zoom: str = ''                 # only with a finished frame
    seconds: float = 0.0           # length of the zoom
    text: Optional[Path] = None    # transparent picture above it


class VideoGenerator:
    """Service class for generating video slideshows from images and videos."""
    
    # Transition pool for random selection
    TRANSITIONS_POOL = [
        "fade", "fadeblack", "fadewhite",
        "wipeleft", "wiperight", "wipeup", "wipedown",
        "slideleft", "slideright", "slideup", "slidedown",
        "smoothleft", "smoothright",
        "circleopen", "circleclose", "radial"
    ]
    
    def __init__(self, project: SlideshowProject):
        """Initialize video generator with project settings."""
        self.project = project
        self.config = ToolsConfig.get_config()
        self.ffmpeg = getattr(settings, 'TOOLS_FFMPEG_PATH', self.config.ffmpeg_path)
        self.ffprobe = getattr(settings, 'TOOLS_FFPROBE_PATH', self.config.ffprobe_path)
        
        # Load project settings
        self.slide_sec = self.project.slide_duration
        self.fps = self.project.fps
        self.width = self.project.width
        self.height = self.project.height
        self.use_transitions = self.project.use_transitions
        self.transition = self.project.transition_type
        self.trans_dur = self.project.transition_duration
        self.video_bitrate = self.project.video_bitrate
        self.audio_bitrate = self.project.audio_bitrate
        self.video_codec = self.project.video_codec or self.get_optimal_codec()
        
        # GOP settings (frames per keyframe)
        self.gop = 75

    def slides(self) -> list:
        """The slides of the project in their order."""
        slides = list(self.project.slides())
        if not slides:
            raise VideoGeneratorError("No media files found in project")
        return slides

    def timeline(self, slides, audio_len: Optional[float], duration_mode: str = 'music') -> Timeline:
        """When each slide is shown.

        By music the slides repeat until it ends; by images, and without
        music, every slide is shown once.
        """
        until = audio_len if duration_mode == 'music' and audio_len else None
        transition = float(self.trans_dur) if self.use_transitions else 0.0
        return timeline_of(slides, self.slide_sec, transition, until)

    def prepare_audio(
        self, audio_path: Optional[Path], seconds: float, audio_len: Optional[float], work_dir: Path,
    ) -> Path:
        """
        Make the music exactly as long as the slides.

        Music that is too short starts again from the beginning, otherwise the
        last slides would be cut off with it. The end is faded out or cut, as
        set in the project. Without music the video gets a silent track.

        Returns the path of the processed file (the input if its length fits).
        """
        if audio_path and audio_len and abs(audio_len - seconds) < 0.05:
            return audio_path

        cmd = [self.ffmpeg, '-y', '-nostdin', '-v', 'error']
        if not audio_path or not audio_len:
            cmd += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
        else:
            if audio_len < seconds:
                cmd += ['-stream_loop', '-1']
            cmd += ['-i', str(audio_path), '-map', '0:a:0']
            if getattr(self.project, 'audio_trim_mode', 'fade') == 'fade':
                fade = min(2.0, seconds)
                cmd += ['-af', f'afade=t=out:st={seconds - fade:.3f}:d={fade:.3f}']
        output_path = work_dir / 'music.wav'
        cmd += ['-t', f'{seconds:.3f}', '-c:a', 'pcm_s16le', str(output_path)]

        try:
            subprocess.run(cmd, capture_output=True, check=True, timeout=300)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
            details = (e.stderr or b'').decode('utf-8', 'replace').strip()[-500:]
            raise VideoGeneratorError(f"Audio processing failed: {details or e}") from e
        return output_path

    @staticmethod
    def is_image(file_path: Path) -> bool:
        """Check if file is an image."""
        return file_path.suffix.lower() in (".jpg", ".jpeg", ".png")
    
    @staticmethod
    def is_video(file_path: Path) -> bool:
        """Check if file is a video."""
        return file_path.suffix.lower() in (".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v")
    
    def get_audio_duration(self, file_path: Path) -> float:
        """Get duration of audio file in seconds."""
        try:
            p = subprocess.run(
                [self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nk=1:nw=1", str(file_path)],
                capture_output=True, text=True, check=True, timeout=30
            )
            return float(p.stdout.strip())
        except (subprocess.CalledProcessError, ValueError, subprocess.TimeoutExpired) as e:
            raise VideoGeneratorError(f"Failed to get audio duration: {e}")
    
    def get_video_duration(self, file_path: Path) -> float:
        """Get duration of video file in seconds."""
        try:
            p = subprocess.run(
                [self.ffprobe, "-v", "error", "-show_entries", "stream=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(file_path)],
                capture_output=True, text=True, check=True, timeout=30
            )
            # May have multiple lines (video+audio), take first
            durations = [float(d.strip()) for d in p.stdout.strip().split('\n') 
                        if d.strip() and d.strip() != 'N/A']
            return durations[0] if durations else 0.0
        except (subprocess.CalledProcessError, ValueError, subprocess.TimeoutExpired) as e:
            raise VideoGeneratorError(f"Failed to get video duration: {e}")
    
    def ff_safe(self, path: Path) -> str:
        """Safely escape path for concat list."""
        return str(path).replace("'", r"'\''")
    
    def get_optimal_codec(self) -> str:
        """Detect optimal video codec (hardware acceleration if available and working)."""
        # Always use libx264 as default - hardware encoders require specific drivers
        # that may not be available in Docker containers
        return "libx264"
        
        # Note: Hardware encoder detection disabled due to Docker environment limitations
        # Hardware encoders (h264_nvenc, h264_qsv, h264_amf) require:
        # - NVIDIA drivers and CUDA for nvenc
        # - Intel Quick Sync for qsv  
        # - AMD drivers for amf
        # These are typically not available in standard Docker containers
    
    def h264_level(self) -> str:
        """Lowest H.264 level, from 4.1 up, that allows the frame size and rate."""
        frame = ((self.width + 15) // 16) * ((self.height + 15) // 16)
        for level, max_frame, max_rate in _H264_LEVELS:
            if frame <= max_frame and frame * self.fps <= max_rate:
                return level
        return _H264_LEVELS[-1][0]

    def video_bitrate_kbit(self) -> int:
        """Video bitrate in kbit/s.

        The default of the project (5 Mbit/s) is meant for up to 1080p30;
        larger or faster video gets more. Another value is used as it is.
        """
        match = re.fullmatch(r'(\d+(?:\.\d+)?)([kKmM]?)', (self.video_bitrate or '').strip())
        kbit = 0
        if match:
            factor = {'k': 1, 'm': 1000, '': 0.001}[match.group(2).lower()]
            kbit = int(float(match.group(1)) * factor)
        if kbit <= 0 or kbit == _DEFAULT_BITRATE_KBIT:
            return _BITRATE_BY_LEVEL[self.h264_level()]
        return kbit

    def video_encoder_args(self, codec: str) -> List[str]:
        """Get video encoder arguments for specified codec."""
        kbit = self.video_bitrate_kbit()
        bitrate = f"{kbit}k"
        common = [
            "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", f"{2 * kbit}k",
            "-g", str(self.gop),
            "-bf", "0",  # No B-frames
            "-pix_fmt", "yuv420p",  # 4:2:0
            "-profile:v", "high", "-level:v", self.h264_level(),
        ]
        color = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
        
        if codec == "h264_nvenc":
            return ["-c:v", "h264_nvenc", "-rc", "cbr", "-preset", "p5", *common, *color]
        
        if codec == "h264_qsv":
            return ["-c:v", "h264_qsv", "-look_ahead", "0", *common, *color]
        
        if codec == "h264_amf":
            return ["-c:v", "h264_amf", "-quality", "quality", *common, *color]
        
        # libx264 - strict CBR, no B-frames, fixed GOP
        return [
            "-c:v", "libx264", "-preset", "veryfast",
            *disa_mp4_args("libx264"),
            *common,
            "-keyint_min", str(self.gop), "-sc_threshold", "0",
            "-x264-params", f"nal-hrd=cbr:vbv-bufsize={2 * kbit}:vbv-maxrate={kbit}:scenecut=0:force-cfr=1:bframes=0",
            *color
        ]
    
    def validate_media(self) -> bool:
        """Validate that all required media files exist."""
        media_files = self.slides()
        audio_files = list(self.project.audio_files.all())
        
        # Check all files exist - handle mounted paths
        for media in media_files:
            if media.media_type == 'title' and not media.file:
                continue
            try:
                media_path = resolve_tools_file_path(media.file, self.config)
                if media_path.exists():
                    continue
            except (ValueError, AttributeError):
                pass
            raise VideoGeneratorError(f"Media file not found: {media.file.name}")

        for audio in audio_files:
            try:
                audio_path = resolve_tools_file_path(audio.file, self.config)
                if audio_path.exists():
                    continue
            except (ValueError, AttributeError):
                pass
            raise VideoGeneratorError(f"Audio file not found: {audio.file.name}")
        
        self._validate_binary(self.ffmpeg, "FFmpeg")
        self._validate_binary(self.ffprobe, "FFprobe")
        
        return True

    def _validate_binary(self, executable: str, display_name: str) -> None:
        """Validate that a configured binary exists and responds to a version probe."""
        resolved_executable = self._resolve_binary_path(executable)
        if resolved_executable is None:
            raise VideoGeneratorError(f"{display_name} executable not found: {executable}")

        cmd = self._build_probe_command(resolved_executable)
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=_FFMPEG_VALIDATE_TIMEOUT_SECONDS,
                text=True,
            )
            self._raise_for_failed_probe(result, display_name, executable)
        except subprocess.TimeoutExpired:
            logger.warning(
                "%s probe timed out after %ss; retrying with %ss",
                display_name,
                _FFMPEG_VALIDATE_TIMEOUT_SECONDS,
                _FFMPEG_VALIDATE_RETRY_TIMEOUT_SECONDS,
            )
            try:
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=_FFMPEG_VALIDATE_RETRY_TIMEOUT_SECONDS,
                    text=True,
                )
                self._raise_for_failed_probe(result, display_name, executable)
            except subprocess.TimeoutExpired as exc:
                raise VideoGeneratorError(
                    f"{display_name} probe timed out after {_FFMPEG_VALIDATE_RETRY_TIMEOUT_SECONDS}s"
                ) from exc
            except FileNotFoundError as exc:
                raise VideoGeneratorError(f"{display_name} executable not found: {executable}") from exc
        except FileNotFoundError as exc:
            raise VideoGeneratorError(f"{display_name} executable not found: {executable}") from exc

    @staticmethod
    def _resolve_binary_path(executable: str) -> Optional[str]:
        """Return the resolved executable path when available."""
        path = Path(executable)
        if path.is_absolute() or path.parent != Path("."):
            return str(path) if path.exists() and os.access(path, os.X_OK) else None
        return shutil.which(executable)

    @staticmethod
    def _build_probe_command(executable: str) -> List[str]:
        """Build a safe version probe command for the given executable."""
        executable_name = Path(executable).name.lower()
        if executable_name.startswith("ffmpeg"):
            return [executable, "-nostdin", "-version"]
        return [executable, "-version"]

    @staticmethod
    def _raise_for_failed_probe(
        result: subprocess.CompletedProcess[str],
        display_name: str,
        executable: str,
    ) -> None:
        """Raise a detailed error when a version probe fails."""
        if result.returncode == 0:
            return

        details = (result.stderr or result.stdout or "").strip()
        if details:
            details = f": {details[:500]}"
        raise VideoGeneratorError(
            f"{display_name} not working: {executable} (exit {result.returncode}){details}"
        )

    def prepare_inputs(self, slides) -> tuple[List[Optional[Path]], Optional[Path]]:
        """Paths of the slides (None: plain colour) and of the music (None without music)."""
        try:
            media_paths = [
                resolve_tools_file_path(slide.file, self.config) if slide.file else None for slide in slides]
            audio = self.project.audio_files.first()
            return media_paths, resolve_tools_file_path(audio.file, self.config) if audio else None
        except (ValueError, AttributeError) as error:
            raise VideoGeneratorError(f"Media file path not found: {error}")

    def prepare_design(self, slides, paths, timeline: Timeline, work_dir: Path) -> List[Optional[Source]]:
        """Draw what the slides need besides their files; None for those never shown.

        A picture on black without zoom and text is left to ffmpeg as it is,
        so slideshows without the newer settings look as they always did.
        """
        size = (self.width, self.height)
        sources: List[Optional[Source]] = [None] * len(slides)
        for index in sorted({item.index for item in timeline.items}):
            slide, path = slides[index], paths[index]
            look = design.look_of(self.project, slide, index)
            text = design.text_layer(self.project, slide, size)
            seconds = float(slide.duration_override or self.slide_sec)
            text_path = None
            if slide.media_type == 'video':
                still = None
            elif look.background == 'black' and not look.zoom and text is None and self.is_image(path):
                still = None
            else:
                try:
                    still = design.compose(path, look, size)
                except (OSError, ValueError, Image.DecompressionBombError) as error:
                    raise VideoGeneratorError(f"Picture cannot be read: {path.name}: {error}") from error
                if text and not look.zoom:
                    still.paste(text, mask=text)
                    text = None
                path = work_dir / f"still_{index:04d}.png"
                still.save(path, compress_level=1)
            if text:
                text_path = work_dir / f"text_{index:04d}.png"
                text.save(text_path, compress_level=1)
            sources[index] = Source(
                path, still is not None, look.background, look.color, look.zoom, seconds, text_path)
        return sources

    def prepare_logo(self, work_dir: Path) -> Optional[Path]:
        """The logo above the whole video."""
        layer = design.logo_layer(self.project, (self.width, self.height))
        if layer is None:
            return None
        path = work_dir / "logo.png"
        layer.save(path, compress_level=1)
        return path

    def _clip_input(self, item: Path, start: float, length: float) -> List[str]:
        """Input arguments for ``length`` seconds of a slide from ``start``."""
        if self.is_image(item):
            return ["-loop", "1", "-framerate", str(self.fps), "-t", f"{length:.3f}", "-i", str(item)]
        if start > 0:
            # Behind its end a video has no picture that could be held.
            video_len = self._video_length(item)
            if video_len:
                start = min(start, max(0.0, video_len - 0.2))
        return ["-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(item)]

    def _video_length(self, item: Path) -> float:
        """Length of a video slide; 0 if it is not known."""
        lengths = self.__dict__.setdefault('_video_lengths', {})
        if item not in lengths:
            try:
                lengths[item] = self.get_video_duration(item)
            except VideoGeneratorError:
                lengths[item] = 0.0
        return lengths[item]

    def _slide_filter(self, source: Source) -> str:
        """Scale one slide to the frame; a short video holds its last frame."""
        size = f"{self.width}:{self.height}"
        before = f"settb=expr=1/{self.fps},fps={self.fps},"
        after = "format=yuv420p,setsar=1,tpad=stop=-1:stop_mode=clone"
        if source.background == 'crop':
            return (f"{before}scale={size}:force_original_aspect_ratio=increase,"
                    f"crop={size},{after}")
        if source.background == 'blur':
            # Blurred in an eighth of the size: looks the same and is much faster.
            small = f"{max(2, self.width // 8)}:{max(2, self.height // 8)}"
            dark = design.BLUR_BRIGHTNESS
            return (
                f"{before}split[front][back];"
                f"[back]scale={small}:force_original_aspect_ratio=increase:out_range=tv,crop={small},"
                f"gblur=sigma={design.BLUR * self.width / 8:.2f},scale={size}:flags=bicubic,format=yuv420p,"
                f"lutyuv=y=16+(val-16)*{dark}:u=128+(val-128)*{dark}:v=128+(val-128)*{dark},setsar=1[dark];"
                f"[front]scale={size}:force_original_aspect_ratio=decrease:out_range=tv,setsar=1[sharp];"
                f"[dark][sharp]overlay=(W-w)/2:(H-h)/2,{after}")
        color = source.color.replace('#', '0x') if source.background == 'color' else 'black'
        return (
            f"{before}scale={size}:force_original_aspect_ratio=decrease,"
            f"pad={size}:(ow-iw)/2:(oh-ih)/2:color={color},{after}"
        )

    def _still_filter(self, source: Source, start: float) -> str:
        """Show a finished frame, zooming on from ``start``."""
        chain = (f"loop=loop=-1:size=1:start=0,settb=expr=1/{self.fps},setpts=N,fps={self.fps},"
                 f"format=yuv420p,setsar=1")
        if source.zoom:
            # zoompan moves in whole pixels, which trembles in a slow zoom.
            zoom = design.zoom_expression(source.zoom, start, source.seconds, self.fps)
            x, y = f"W*(1-1/{zoom})/2", f"H*(1-1/{zoom})/2"
            chain += (f",perspective=x0='{x}':y0='{y}':x1='W-{x}':y1='{y}':x2='{x}':y2='H-{y}'"
                      f":x3='W-{x}':y3='H-{y}':interpolation=cubic:eval=frame")
        return chain

    def _slide_graph(self, source: Source, start: float, length: float, first: int, name: str):
        """Inputs from number ``first`` on and the filters that make ``[name]``."""
        if source.is_still:
            inputs, chain = ["-i", str(source.path)], self._still_filter(source, start)
        else:
            inputs, chain = self._clip_input(source.path, start, length), self._slide_filter(source)
        # Link names inside a chain must differ between two slides.
        for link in ('front', 'back', 'dark', 'sharp'):
            chain = chain.replace(f"[{link}]", f"[{name}_{link}]")
        if source.text is None:
            return inputs, f"[{first}:v]{chain}[{name}]"
        return [*inputs, "-i", str(source.text)], (
            f"[{first}:v]{chain}[{name}_plain];[{name}_plain][{first + 1}:v]overlay=format=yuv420[{name}]")

    def _segment_output(self, frames: int, out: Path) -> List[str]:
        return [
            "-frames:v", str(frames), "-an",
            "-fps_mode", "cfr", "-r", str(self.fps),
            *self.video_encoder_args(self.video_codec),
            "-video_track_timescale", "25000",
            str(out),
        ]

    def build_segments(
            self, sources: List[Optional[Source]], timeline: Timeline, work_dir: Path,
            logo: Optional[Path] = None) -> List[tuple[List[str], Path]]:
        """FFmpeg commands for the pieces of the slideshow.

        One command for the still part of every slide and one for every
        transition, each with at most two slides. A single xfade chain over
        all slides keeps frames of every input in memory; with long music
        (52 slides for 15 minutes) that took 7 GB and the kernel killed it.
        The pieces have identical encoding and are joined without
        re-encoding by :meth:`build_concat_command`. They are cut at whole
        frames of the common timeline, so many slides do not add up to a
        difference in length.
        """
        segments = []
        items = timeline.items

        def add(first: float, last: float, inputs, graph: str) -> None:
            """``graph`` ends with the picture without the logo, ``[picture]``."""
            frames = round(last * self.fps) - round(first * self.fps)
            if frames < 1:
                return
            shown = "[picture]"
            if logo:
                number = inputs.count("-i")
                inputs = [*inputs, "-i", str(logo)]
                graph += f";[picture][{number}:v]overlay=format=yuv420[marked]"
                shown = "[marked]"
            out = work_dir / f"seg_{len(segments):04d}.mp4"
            segments.append(([
                self.ffmpeg, "-y", "-nostdin", "-v", "error",
                *inputs, "-filter_complex", graph, "-map", shown,
                *self._segment_output(frames, out),
            ], out))

        for number, item in enumerate(items):
            source = sources[item.index]
            following = items[number + 1] if number + 1 < len(items) else None
            body_start = item.start + item.transition
            body_end = following.start if following else item.end
            add(body_start, body_end, *self._slide_graph(
                source, item.transition, max(body_end - body_start, 1 / self.fps), 0, 'picture'))
            if following and following.transition * self.fps >= 1:
                trans = following.transition
                tname = random.choice(self.TRANSITIONS_POOL) if self.transition == "random" else self.transition
                old, old_graph = self._slide_graph(source, following.start - item.start, trans, 0, 'old')
                new, new_graph = self._slide_graph(
                    sources[following.index], 0.0, trans, old.count("-i"), 'new')
                add(following.start, following.start + trans, [*old, *new],
                    f"{old_graph};{new_graph};"
                    f"[old][new]xfade=transition={tname}:duration={trans:.3f}:offset=0[picture]")
        return segments

    def build_concat_command(
            self, segments: List[Path], audio: Path, out_path: Path, work_dir: Path,
            seconds: float, audio_start: float = 0.0) -> List[str]:
        """Join the encoded pieces without re-encoding and add the audio."""
        concat_file = work_dir / "segments.txt"
        with open(concat_file, "w", encoding="utf-8") as f:
            for segment in segments:
                f.write(f"file '{self.ff_safe(segment)}'\n")
        cmd = [
            self.ffmpeg, "-y", "-nostdin",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            *(["-ss", f"{audio_start:.3f}"] if audio_start else []), "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", self.audio_bitrate,
        ]
        if not self._is_mounted_output(out_path):
            cmd += ["-movflags", "+faststart"]
        cmd += ["-video_track_timescale", "25000", "-t", f"{seconds:.3f}", "-shortest", str(out_path)]
        return cmd

    def _is_mounted_output(self, out_path: Path) -> bool:
        """+faststart rewrites the whole file at the end; not on NFS/CIFS."""
        output_path_config = self.config.get_effective_output_path()
        return bool(output_path_config) and str(out_path).startswith(
            str(Path(output_path_config).resolve()))

    def generate(self, progress_callback: Optional[Callable[[str], None]] = None) -> Path:
        """Make the video of the project; it replaces the one made before.

        Until it is complete the earlier video stays as it is.
        """
        return self._make(
            'output', f"{self.project.name.replace(' ', '_').replace('/', '-')}_{self.project.id}.mp4",
            progress_callback)

    def generate_preview(self, slide_id: int) -> Path:
        """Make a short sample in low quality, starting with the given slide."""
        shorter = PREVIEW_HEIGHT / self.height
        self.width, self.height = 2 * round(self.width * shorter / 2), PREVIEW_HEIGHT
        self.video_bitrate, self.audio_bitrate = '1M', '128k'
        return self._make('preview', f"{uuid.uuid4().hex}.mp4", None, from_slide=slide_id)

    def output_base(self) -> Path:
        """Folder the paths of made videos are relative to."""
        return Path(self.config.get_effective_output_path() or settings.MEDIA_ROOT).resolve()

    def _make(self, folder: str, filename: str, progress_callback, from_slide: Optional[int] = None) -> Path:
        """Render the project, or a sample from one slide on, into ``folder``."""
        self.validate_media()
        slides = self.slides()
        media_paths, audio_path = self.prepare_inputs(slides)
        audio_len = self.get_audio_duration(audio_path) if audio_path else None
        timeline = self.timeline(slides, audio_len, getattr(self.project, 'duration_mode', 'music'))
        total, start = timeline.seconds, 0.0
        if from_slide is not None:
            index = next((n for n, slide in enumerate(slides) if slide.pk == from_slide), None)
            start = None if index is None else timeline.start_of(index)
            if start is None:
                raise VideoGeneratorError("The video ends before this slide is shown.")
            timeline = timeline.part(index, PREVIEW_SECONDS)

        output_dir = self.output_base() / f"tools/slideshow/{self.project.id}/{folder}"
        output_dir.mkdir(parents=True, exist_ok=True)
        unfinished = output_dir / f"unfinished_{uuid.uuid4().hex}.mp4"
        if progress_callback:
            progress_callback("Starting video generation...")
        try:
            with tempfile.TemporaryDirectory(prefix="oktools_slideshow_parts_") as parts:
                audio = self.prepare_audio(audio_path, total, audio_len, Path(parts))
                sources = self.prepare_design(slides, media_paths, timeline, Path(parts))
                logo = self.prepare_logo(Path(parts))
                try:
                    self._render(sources, audio, unfinished, timeline, progress_callback, start, logo)
                except _FfmpegFailed as failure:
                    # Hardware encoders need drivers the container may not have.
                    hardware = self.video_codec in ("h264_nvenc", "h264_qsv", "h264_amf")
                    if not hardware or "Cannot load" not in failure.output:
                        raise
                    logger.warning(f"Hardware encoder {self.video_codec} failed, falling back to libx264")
                    self.video_codec = "libx264"
                    self._render(sources, audio, unfinished, timeline, progress_callback, start, logo)
            if not unfinished.exists():
                raise VideoGeneratorError("Output file was not created")
            target = output_dir / filename
            try:
                unfinished.replace(target)
            except OSError:
                # A share may refuse to replace a video somebody is watching.
                target = output_dir / f"{target.stem}_{uuid.uuid4().hex[:6]}.mp4"
                unfinished.replace(target)
        except _FfmpegFailed as failure:
            raise VideoGeneratorError(
                f"Video generation failed: FFmpeg failed with return code "
                f"{failure.returncode}:\n{failure.output}")
        except VideoGeneratorError:
            raise
        except Exception as e:
            raise VideoGeneratorError(f"Video generation failed: {str(e)}")
        finally:
            unfinished.unlink(missing_ok=True)
        if progress_callback:
            progress_callback("Video generation completed successfully")
        return target

    def _render(self, sources, audio_path, output_path, timeline, progress_callback, audio_start=0.0,
                logo=None) -> None:
        """Run the FFmpeg steps that write ``output_path``."""
        # Pieces are written locally: many small files on the NAS are slow.
        with tempfile.TemporaryDirectory(prefix="oktools_slideshow_") as tmp:
            work_dir = Path(tmp)
            segments = self.build_segments(sources, timeline, work_dir, logo)
            for number, (cmd, _out) in enumerate(segments, start=1):
                if progress_callback:
                    progress_callback(f"Segment {number}/{len(segments)}")
                self._run_ffmpeg(cmd, None)
            self._run_ffmpeg(
                self.build_concat_command(
                    [out for _cmd, out in segments], audio_path, output_path, work_dir,
                    timeline.seconds, audio_start),
                progress_callback)

    def _run_ffmpeg(self, cmd: List[str], progress_callback) -> None:
        """Run one FFmpeg command; raise _FfmpegFailed with the last stderr lines."""
        logger.debug(f"FFmpeg command: {' '.join(cmd[:10])}... (truncated)")
        process = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, bufsize=1, universal_newlines=True)
        error_lines = []
        if process.stderr is not None:
            for line in process.stderr:
                line = line.strip()
                if progress_callback and ("time=" in line or "frame=" in line):
                    progress_callback(line)
                else:
                    error_lines.append(line)
                    del error_lines[:-50]
        process.wait()
        if process.returncode != 0:
            output = "\n".join(error_lines[-20:]) if error_lines else "Unknown error (no stderr output)"
            raise _FfmpegFailed(process.returncode, output)


class _FfmpegFailed(Exception):
    """One FFmpeg run ended with a non-zero exit code."""

    def __init__(self, returncode: int, output: str):
        super().__init__(f"ffmpeg exit {returncode}")
        self.returncode = returncode
        self.output = output
