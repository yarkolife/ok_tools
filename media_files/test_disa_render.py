"""DISA must be able to read the scan type from the video packets (18635)."""

from media_files.rendering.ffmpeg import render_plain_encode
from pathlib import Path
from tempfile import TemporaryDirectory
from tools.rendering.h264 import disa_mp4_args
from tools.rendering.presets import EncodePreset
from unittest import TestCase, skipUnless
import json
import shutil
import subprocess


class DisaRenderTest(TestCase):
    def test_other_codecs_are_unchanged(self):
        self.assertEqual(disa_mp4_args("libx265"), [])

    @skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_plain_mp4_has_in_band_headers(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            output = Path(directory) / "output.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25",
                "-t", "1", "-c:v", "libx264", str(source),
            ], check=True)
            render_plain_encode(
                main_video=str(source), output_mp4=str(output),
                encode=EncodePreset(name="test", width=320, height=180, fps=25),
            )
            # Inspect the MP4 packet itself. A conversion to Annex B would insert
            # SPS/PPS from avcC and make this test pass on the broken file.
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                "-show_entries", "packet=pos,size:stream=nal_length_size,field_order,start_time",
                "-of", "json", str(output),
            ]))
            stream = info["streams"][0]
            self.assertEqual(stream["field_order"], "progressive")
            self.assertEqual(float(stream["start_time"]), 0)
            packet = info["packets"][0]
            with output.open("rb") as video:
                video.seek(int(packet["pos"]))
                data = video.read(int(packet["size"]))
            length_size = int(stream["nal_length_size"])
            types = []
            while data:
                size = int.from_bytes(data[:length_size], "big")
                types.append(data[length_size] & 31)
                data = data[length_size + size:]
            # AUD, SPS and PPS must precede the first IDR slice. Ignore SEI.
            self.assertEqual([t for t in types if t != 6][:4], [9, 7, 8, 5])
