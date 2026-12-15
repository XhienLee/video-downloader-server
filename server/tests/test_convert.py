"""H.264 conversion and the quality choice for vertical videos."""
import shutil
import subprocess

import pytest

from stashd.engine import VIDEO_FORMAT, to_h264, video_codec, video_sort

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed")


def _make(path, codec):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=180x320:rate=10:duration=1",
                    "-f", "lavfi", "-i", "sine=duration=1", "-shortest", "-c:v", codec, "-c:a", "aac", str(path)], check=True)


@needs_ffmpeg
def test_vp9_becomes_h264(tmp_path):
    f = tmp_path / "x.mp4"
    _make(f, "libvpx-vp9")
    stages = []
    to_h264(f, stages.append, lambda: False)
    assert video_codec(f) == "h264"
    assert stages == ["processing"]
    assert [p.name for p in tmp_path.iterdir()] == ["x.mp4"]  # no temp file left behind


@needs_ffmpeg
def test_h264_is_left_alone(tmp_path):
    f = tmp_path / "x.mp4"
    _make(f, "libx264")
    before = f.stat().st_mtime_ns
    stages = []
    to_h264(f, stages.append, lambda: False)
    assert f.stat().st_mtime_ns == before and stages == []


def _pick(formats, quality):
    yt_dlp = pytest.importorskip("yt_dlp")
    h = int(quality.rstrip("p"))
    info = {"id": "x", "title": "t", "extractor": "x", "extractor_key": "X", "webpage_url": "https://x",
            "formats": [{"url": f"https://x/{f[0]}", "format_id": f[0], "width": f[1], "height": f[2], "vcodec": f[3],
                         "acodec": "none", "ext": "mp4", "tbr": f[4], "protocol": "https"} for f in formats]
            + [{"url": "https://x/a", "format_id": "a", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a", "tbr": 128, "protocol": "https"}]}
    o = {"format": VIDEO_FORMAT, "format_sort": video_sort(h), "quiet": True, "simulate": True}
    with yt_dlp.YoutubeDL(o) as y:
        return y.process_ie_result(info, download=False)["format_id"]


def test_vertical_720p_counts_its_shorter_side():
    shorts = [("v1920", 1080, 1920, "avc1", 4000), ("v1280", 720, 1280, "avc1", 2000), ("v854", 480, 854, "avc1", 900)]
    assert _pick(shorts, "720p") == "v1280+a"  # the old height filter found nothing here
    assert _pick(shorts, "1080p") == "v1920+a"


def test_h264_wins_at_the_same_quality():
    fmts = [("vp", 1920, 1080, "vp09", 3000), ("av", 1920, 1080, "av01", 2000), ("avc", 1920, 1080, "avc1", 4000),
            ("avc720", 1280, 720, "avc1", 2000)]
    assert _pick(fmts, "1080p") == "avc+a"
    assert _pick(fmts, "720p") == "avc720+a"


def test_low_quality_h264_does_not_beat_a_better_codec():
    # vertical video: only a 360p H.264 exists next to a 720p AV1 file; the user asked for 720p
    fmts = [("avc360", 360, 640, "avc1", 400), ("av720", 720, 1280, "av01", 1500)]
    assert _pick(fmts, "720p") == "av720+a"


def test_requested_quality_beats_codec_preference():
    # H.264 only exists at 1080p, VP9 at 720p; asking for 720p must not return the 1080p file
    fmts = [("avc1080", 1920, 1080, "avc1", 4000), ("vp720", 1280, 720, "vp09", 1500)]
    assert _pick(fmts, "720p") == "vp720+a"
