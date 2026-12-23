"""Slideshows with transitions are encoded piece by piece.

One xfade chain over all slides kept frames of every input in memory: 15
minutes of music (52 slides) took 7 GB and the kernel killed ffmpeg.
"""

from pathlib import Path
from tools.services.slideshow_timeline import build_timeline
from tools.services.video_generator import Source
from tools.services.video_generator import VideoGenerator
from types import SimpleNamespace
import json
import pytest
import shutil
import subprocess


def _generator(slide=20.0, trans=2.0, fps=25, width=1920, height=1080):
    generator = VideoGenerator.__new__(VideoGenerator)
    generator.ffmpeg = 'ffmpeg'
    generator.ffprobe = 'ffprobe'
    generator.slide_sec = slide
    generator.trans_dur = trans
    generator.fps = fps
    generator.width = width
    generator.height = height
    generator.transition = 'random'
    generator.use_transitions = True
    generator.video_bitrate = '5M'
    generator.audio_bitrate = '256k'
    generator.video_codec = 'libx264'
    generator.gop = 75
    generator.config = SimpleNamespace(get_effective_output_path=lambda: '')
    return generator


def _inputs(cmd):
    return cmd.count('-i')


def test_long_music_needs_no_command_with_more_than_two_inputs(tmp_path):
    generator = _generator()
    media = [Source(Path(f'/m/{n}.jpg')) for n in range(8)]
    timeline = build_timeline([20.0] * 8, 2.0, 923.3)

    segments = generator.build_segments(media, timeline, tmp_path)

    assert max(_inputs(cmd) for cmd, _out in segments) <= 2
    # 52 slides as before: 52 still parts and 51 transitions.
    assert len(timeline.items) == 52
    assert len(segments) == 52 + 51


@pytest.mark.parametrize('durations,trans,until', [
    ([20.0, 20.0], 2.0, 100.0), ([3.33, 1.07, 0.5, 7.77] * 25, 0.33, None), ([0.7] * 90, 0.0, None)])
def test_pieces_add_up_to_the_timeline(tmp_path, durations, trans, until):
    media = [Source(Path(f'/m/{n}.jpg')) for n in range(len(durations))]
    timeline = build_timeline(durations, trans, until)

    segments = _generator().build_segments(media, timeline, tmp_path)

    frames = sum(int(cmd[cmd.index('-frames:v') + 1]) for cmd, _out in segments)
    assert frames == round(timeline.seconds * 25)


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg not installed')
def test_slideshow_is_rendered_and_as_long_as_the_music(tmp_path):
    generator = _generator(slide=2.0, trans=0.5, width=320, height=180)
    images = []
    for n, colour in enumerate(['red', 'blue', 'green']):
        image = tmp_path / f'{n}.png'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                        f'color=c={colour}:s=400x300', '-frames:v', '1', str(image)], check=True)
        images.append(image)
    audio = tmp_path / 'music.m4a'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'sine=d=7.3',
                    '-c:a', 'aac', str(audio)], check=True)
    out = tmp_path / 'show.mp4'

    generator._render([Source(image) for image in images], audio, out, build_timeline([2.0] * 3, 0.5, 7.3), None)

    probe = json.loads(subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,width,height',
         '-of', 'json', str(out)], capture_output=True, text=True, check=True).stdout)
    assert float(probe['format']['duration']) == pytest.approx(7.3, abs=0.15)
    video = [s for s in probe['streams'] if s['codec_type'] == 'video'][0]
    assert (video['width'], video['height']) == (320, 180)
    assert not list(tmp_path.glob('seg_*'))  # pieces stay in their own temporary folder
