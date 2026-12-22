"""Video generator service for slideshow creation."""

from django.conf import settings
from pathlib import Path
from tools.models import SlideshowProject
from tools.models import ToolsConfig
from tools.rendering.h264 import disa_mp4_args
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


class VideoGeneratorError(Exception):
    """Exception raised by VideoGenerator."""
    pass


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

    def effective_transition(self) -> float:
        """Seconds two slides overlap; a transition is at most half a slide."""
        if not self.use_transitions:
            return 0.0
        return min(float(self.trans_dur), float(self.slide_sec) / 2)

    def calculate_total_duration(self, audio_len: float, duration_mode: str = 'music') -> float:
        """
        Calculate total video duration based on mode.

        Args:
            audio_len: Duration of audio file in seconds
            duration_mode: 'music' (use audio duration) or 'images' (use image count * slide_duration)

        Returns:
            Total duration in seconds
        """
        if duration_mode == 'music':
            return audio_len

        # Image-based duration
        media_files = list(self.project.media_files.all().order_by('order'))
        if not media_files:
            raise VideoGeneratorError("No media files found in project")

        # Every file is shown once. Neighbouring slides overlap during a
        # transition, so transitions make the video shorter, not longer.
        count = len(media_files)
        return count * self.slide_sec - (count - 1) * self.effective_transition()

    def prepare_audio_for_images_mode(
        self, audio_path: Path, image_duration: float, audio_duration: float, work_dir: Path,
    ) -> Path:
        """
        Make the music exactly as long as the images.

        Music that is too short starts again from the beginning, otherwise the
        last images would be cut off with it. The end is faded out or cut, as
        set in the project.

        Args:
            audio_path: Path to original audio file
            image_duration: Total duration of images in seconds
            audio_duration: Duration of audio file in seconds
            work_dir: Folder for the processed file

        Returns:
            Path to processed audio file (the input if the length already fits)
        """
        if abs(audio_duration - image_duration) < 0.05:
            return audio_path

        cmd = [self.ffmpeg, '-y', '-nostdin', '-v', 'error']
        if audio_duration < image_duration:
            cmd += ['-stream_loop', '-1']
        cmd += ['-i', str(audio_path), '-map', '0:a:0']
        if getattr(self.project, 'audio_trim_mode', 'fade') == 'fade':
            fade = min(2.0, image_duration)
            cmd += ['-af', f'afade=t=out:st={image_duration - fade:.3f}:d={fade:.3f}']
        output_path = work_dir / 'music.wav'
        cmd += ['-t', f'{image_duration:.3f}', '-c:a', 'pcm_s16le', str(output_path)]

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
    
    def compute_tail_for_xfade(self, num_images: int, audio_len: float) -> float:
        """
        Calculate how much to add to last slide to match audio length.
        
        Base length of xfade chain with N slides:
        base = N*SLIDE_SEC - (N-1)*TRANS_DUR
        Return how much to add to last slide to make video >= audio.
        """
        if num_images <= 0:
            return 0.0
        base = num_images * self.slide_sec - (num_images - 1) * self.trans_dur
        tail = max(0.0, audio_len - base)
        return round(tail, 3)
    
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
        media_files = list(self.project.media_files.all().order_by('order'))
        if not media_files:
            raise VideoGeneratorError("No media files found in project")
        
        audio_files = list(self.project.audio_files.all())
        if not audio_files:
            raise VideoGeneratorError("No audio file found in project")
        
        # Check all files exist - handle mounted paths
        for media in media_files:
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

    def prepare_inputs(self) -> tuple[List[Path], Path]:
        """Prepare media and audio file paths, sorted by order."""
        # Get media files ordered by order field (ascending)
        media_files = list(self.project.media_files.all().order_by('order', 'id'))
        
        # Log order for debugging
        import logging
        logger = logging.getLogger('django')
        logger.debug(f"Preparing inputs for project {self.project.id}: {len(media_files)} media files in order: {[f'{m.id}(order={m.order})' for m in media_files]}")
        
        # Resolve media file paths
        media_paths = []
        for m in media_files:
            try:
                media_paths.append(resolve_tools_file_path(m.file, self.config))
            except (ValueError, AttributeError):
                raise VideoGeneratorError(f"Media file path not found: {m.file.name}")
        
        audio_files = list(self.project.audio_files.all())
        if not audio_files:
            raise VideoGeneratorError("No audio file found")
        
        # Resolve audio file path
        audio = audio_files[0]
        try:
            audio_path = resolve_tools_file_path(audio.file, self.config)
        except (ValueError, AttributeError):
            raise VideoGeneratorError(f"Audio file path not found: {audio.file.name}")
        
        return media_paths, audio_path
    
    def plan_xfade_slides(self, media: List[Path], audio_len: float) -> tuple[List[tuple[Path, float]], float]:
        """Slides of the transition timeline and the transition length.

        Returns ``[(file, seconds shown), ...]`` and the transition length.
        Slides repeat cyclically until the audio is covered; the last one is
        extended to end with the audio. Transition k starts at
        ``k * (slide - transition)``, as one long xfade chain would place it.
        A transition longer than half a slide would overlap the next one, so
        it is cut to half a slide.
        """
        if not media:
            raise VideoGeneratorError("No media files provided")
        trans = self.effective_transition()
        step = max(0.01, self.slide_sec - trans)
        needed = 1
        covered = self.slide_sec
        # The tolerance keeps rounding errors from adding a slide.
        while covered < audio_len - 0.001:
            needed += 1
            covered += step
        base = needed * self.slide_sec - (needed - 1) * trans
        tail = max(0.0, audio_len - base)
        slides = [
            (media[i % len(media)], self.slide_sec + (tail if i == needed - 1 else 0.0))
            for i in range(needed)
        ]
        return slides, trans

    def _clip_input(self, item: Path, start: float, length: float) -> List[str]:
        """Input arguments for ``length`` seconds of a slide from ``start``."""
        if self.is_image(item):
            return ["-loop", "1", "-framerate", str(self.fps), "-t", f"{length:.3f}", "-i", str(item)]
        return ["-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(item)]

    def _slide_filter(self) -> str:
        """Scale and pad one slide; a short video holds its last frame."""
        return (
            f"settb=expr=1/{self.fps},fps={self.fps},"
            f"scale={self.width}:{self.height}:force_original_aspect_ratio=decrease,"
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"format=yuv420p,setsar=1,tpad=stop=-1:stop_mode=clone"
        )

    def _segment_output(self, length: float, out: Path) -> List[str]:
        return [
            "-t", f"{length:.3f}", "-an",
            "-fps_mode", "cfr", "-r", str(self.fps),
            *self.video_encoder_args(self.video_codec),
            "-video_track_timescale", "25000",
            str(out),
        ]

    def build_xfade_segments(self, media: List[Path], audio_len: float, work_dir: Path) -> List[tuple[List[str], Path]]:
        """FFmpeg commands for the pieces of a slideshow with transitions.

        One command for the still part of every slide and one for every
        transition, each with at most two inputs. A single xfade chain over
        all slides keeps frames of every input in memory; with long music
        (52 slides for 15 minutes) that took 7 GB and the kernel killed it.
        The pieces have identical encoding and are joined without
        re-encoding by :meth:`build_concat_command`.
        """
        slides, trans = self.plan_xfade_slides(media, audio_len)
        last = len(slides) - 1
        min_len = 1.0 / self.fps
        vf = self._slide_filter()
        segments = []

        def target() -> Path:
            return work_dir / f"seg_{len(segments):04d}.mp4"

        for i, (item, shown) in enumerate(slides):
            head = trans if i > 0 else 0.0
            body = shown - head - (trans if i < last else 0.0)
            if body >= min_len:
                out = target()
                segments.append(([
                    self.ffmpeg, "-y", "-nostdin", "-v", "error",
                    *self._clip_input(item, head, body),
                    "-vf", vf,
                    *self._segment_output(body, out),
                ], out))
            if i < last and trans >= min_len:
                following = slides[i + 1][0]
                tname = random.choice(self.TRANSITIONS_POOL) if self.transition == "random" else self.transition
                out = target()
                segments.append(([
                    self.ffmpeg, "-y", "-nostdin", "-v", "error",
                    *self._clip_input(item, shown - trans, trans),
                    *self._clip_input(following, 0.0, trans),
                    "-filter_complex",
                    f"[0:v]{vf}[a];[1:v]{vf}[b];"
                    f"[a][b]xfade=transition={tname}:duration={trans:.3f}:offset=0[v]",
                    "-map", "[v]",
                    *self._segment_output(trans, out),
                ], out))
        return segments

    def build_concat_command(self, segments: List[Path], audio: Path, out_path: Path, work_dir: Path) -> List[str]:
        """Join the encoded pieces without re-encoding and add the audio."""
        concat_file = work_dir / "segments.txt"
        with open(concat_file, "w", encoding="utf-8") as f:
            for segment in segments:
                f.write(f"file '{self.ff_safe(segment)}'\n")
        cmd = [
            self.ffmpeg, "-y", "-nostdin",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", self.audio_bitrate,
        ]
        if not self._is_mounted_output(out_path):
            cmd += ["-movflags", "+faststart"]
        cmd += ["-video_track_timescale", "25000", "-shortest", str(out_path)]
        return cmd

    def _is_mounted_output(self, out_path: Path) -> bool:
        """+faststart rewrites the whole file at the end; not on NFS/CIFS."""
        output_path_config = self.config.get_effective_output_path()
        return bool(output_path_config) and str(out_path).startswith(
            str(Path(output_path_config).resolve()))

    def build_simple_command(self, media: List[Path], audio: Path, out_path: Path, audio_len: float) -> List[str]:
        """Build simple concat command without transitions."""
        # Create concat file
        concat_file = out_path.parent / "concat_list.txt"
        full = int(audio_len // self.slide_sec)
        rem = round(audio_len - full * self.slide_sec, 1)
        if full == 0:
            rem = max(int(audio_len), 1)
        
        with open(concat_file, "w", encoding="utf-8") as f:
            idx = 0
            for _ in range(full):
                item = media[idx % len(media)]
                f.write(f"file '{self.ff_safe(item)}'\n")
                if self.is_video(item):
                    f.write(f"inpoint 0\n")
                    f.write(f"outpoint {self.slide_sec}\n")
                f.write(f"duration {self.slide_sec}\n")
                idx += 1
            
            if rem > 0:
                last = media[idx % len(media)]
                f.write(f"file '{self.ff_safe(last)}'\n")
                if self.is_video(last):
                    f.write(f"inpoint 0\n")
                    f.write(f"outpoint {rem}\n")
                f.write(f"duration {rem}\n")
                f.write(f"file '{self.ff_safe(last)}'\n")
            elif full > 0:
                last = media[(idx-1) % len(media)]
                f.write(f"file '{self.ff_safe(last)}'\n")
        
        vf = (
            f"scale={self.width}:{self.height}:force_original_aspect_ratio=decrease,"
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"format=yuv420p,setsar=1"
        )
        
        vargs = self.video_encoder_args(self.video_codec)
        
        # Check if output is in mounted storage (network path)
        # Don't use +faststart for network paths as it requires file rewrite at the end
        # which can cause issues with NFS/CIFS
        output_path_config = self.config.get_effective_output_path()
        is_mounted_path = output_path_config and str(out_path).startswith(str(Path(output_path_config).resolve()))
        
        cmd = [
            self.ffmpeg, "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0",
            "-fps_mode", "cfr", "-r", str(self.fps),
            "-vf", vf,
            *vargs,
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", self.audio_bitrate,
        ]
        
        # Only use faststart for local paths (not mounted network storage)
        if not is_mounted_path:
            cmd.append("-movflags")
            cmd.append("+faststart")
        
        cmd.extend([
            "-video_track_timescale", "25000",
            "-shortest",
            str(out_path)
        ])
        return cmd
    
    def generate(self, progress_callback: Optional[Callable[[str], None]] = None) -> Path:
        """
        Generate video slideshow.
        
        Args:
            progress_callback: Optional callback function for progress updates
            
        Returns:
            Path to generated video file
            
        Raises:
            VideoGeneratorError: If generation fails
        """
        # Validate inputs
        self.validate_media()
        
        # Prepare file paths
        media_paths, audio_path = self.prepare_inputs()
        
        # Get audio duration
        audio_len = self.get_audio_duration(audio_path)

        # Calculate total duration based on mode
        duration_mode = getattr(self.project, 'duration_mode', 'music')
        total_duration = self.calculate_total_duration(audio_len, duration_mode)

        # Determine output path - use mounted path from config if available
        output_path_config = self.config.get_effective_output_path()
        if output_path_config:
            # Use mounted output path
            output_base = Path(output_path_config)
            output_dir = output_base / f"tools/slideshow/{self.project.id}/output"
        else:
            # Fallback to MEDIA_ROOT
            output_dir = Path(settings.MEDIA_ROOT) / f"tools/slideshow/{self.project.id}/output"
        
        output_dir.mkdir(parents=True, exist_ok=True)
        output_filename = f"{self.project.name.replace(' ', '_')}_{self.project.id}.mp4"
        output_path = output_dir / output_filename
        
        if progress_callback:
            progress_callback("Starting video generation...")

        audio_dir = tempfile.TemporaryDirectory(prefix="oktools_slideshow_audio_")
        try:
            if duration_mode == 'images':
                audio_path = self.prepare_audio_for_images_mode(
                    audio_path, total_duration, audio_len, Path(audio_dir.name))
            try:
                self._render(media_paths, audio_path, output_path, total_duration, progress_callback)
            except _FfmpegFailed as failure:
                # Hardware encoders need drivers the container may not have.
                hardware = self.video_codec in ("h264_nvenc", "h264_qsv", "h264_amf")
                if not hardware or "Cannot load" not in failure.output:
                    raise
                logger.warning(f"Hardware encoder {self.video_codec} failed, falling back to libx264")
                self.video_codec = "libx264"
                self._render(media_paths, audio_path, output_path, total_duration, progress_callback)
        except _FfmpegFailed as failure:
            raise VideoGeneratorError(
                f"Video generation failed: FFmpeg failed with return code "
                f"{failure.returncode}:\n{failure.output}")
        except VideoGeneratorError:
            raise
        except Exception as e:
            raise VideoGeneratorError(f"Video generation failed: {str(e)}")
        finally:
            audio_dir.cleanup()

        if not output_path.exists():
            raise VideoGeneratorError("Output file was not created")
        if progress_callback:
            progress_callback("Video generation completed successfully")
        return output_path

    def _render(self, media_paths, audio_path, output_path, total_duration, progress_callback) -> None:
        """Run the FFmpeg steps that write ``output_path``."""
        if not self.use_transitions:
            self._run_ffmpeg(
                self.build_simple_command(media_paths, audio_path, output_path, total_duration),
                progress_callback)
            return
        # Pieces are written locally: many small files on the NAS are slow.
        with tempfile.TemporaryDirectory(prefix="oktools_slideshow_") as tmp:
            work_dir = Path(tmp)
            segments = self.build_xfade_segments(media_paths, total_duration, work_dir)
            for number, (cmd, _out) in enumerate(segments, start=1):
                if progress_callback:
                    progress_callback(f"Segment {number}/{len(segments)}")
                self._run_ffmpeg(cmd, None)
            self._run_ffmpeg(
                self.build_concat_command([out for _cmd, out in segments], audio_path, output_path, work_dir),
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
