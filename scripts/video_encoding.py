"""H.264 encoder selection and FFmpeg options for splitting and assembly."""

import subprocess
import sys


def video_args(encoder, *, split=False):
    """Test hardware once per encode job. Working parts use the faster presets."""
    if encoder == "auto":
        candidate = "h264_videotoolbox" if sys.platform == "darwin" else "h264_nvenc"
        probe = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=256x256:duration=0.1",
                                "-c:v", candidate, "-f", "null", "-"], capture_output=True)  # fmt: skip
        encoder = candidate if probe.returncode == 0 else "libx264"
    if "nvenc" in encoder:
        quality = ["-preset", "p5", "-cq", "20"] if split else ["-cq", "19"]
    elif "videotoolbox" in encoder:
        quality = ["-q:v", "65"]
    else:
        quality = ["-preset", "veryfast", "-crf", "18"] if split else ["-crf", "18"]
    return ["-c:v", encoder, *quality]
