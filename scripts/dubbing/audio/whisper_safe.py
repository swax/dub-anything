"""faster-whisper with what it needs here to load, to decode and to align words.

CTranslate2 before 4.8.1 divides by zero when an alignment window has fewer
than two mel frames. A trailing Whisper segment can reach this even in a long
recording. Keep the existing CUDA/cuDNN setup and discard only those timings.
See https://github.com/OpenNMT/CTranslate2/pull/2065.
"""

import ctypes
import logging
import os
import pathlib
import sys
from numbers import Integral

from dubbing import core  # noqa: F401 (it names the model cache before huggingface_hub is imported)
from dubbing.runtime import cpus

import av
from faster_whisper import WhisperModel as BaseWhisperModel
from faster_whisper.audio import decode_audio as decode_audio

LOG = logging.getLogger(__name__)
av_open = av.open


def open_media(*args, **kwargs):
    """av.open for PyAV 19 too, which dropped an argument that decode_audio still passes."""
    try:
        return av_open(*args, **kwargs)
    except TypeError:
        kwargs.pop("metadata_errors", None)
        return av_open(*args, **kwargs)


av.open = open_media


def load_cudnn8():
    """Preload the cuDNN 8 libraries CTranslate2 needs on CUDA (PyTorch ships
    cuDNN 9; the backend does the same in backend/core/cudnn8.py)."""
    if sys.platform == "win32":
        lib = pathlib.Path(sys.prefix) / "Lib" / "site-packages" / "cudnn8_compat" / "nvidia" / "cudnn" / "bin"
        if lib.is_dir():
            load_cudnn8.cookie = os.add_dll_directory(str(lib))  # must stay alive
            for dll in sorted(lib.glob("cudnn*64_8.dll")):
                ctypes.CDLL(str(dll))
        return
    # Linux: the loader finds a library CTranslate2 asks for by name once it is
    # loaded globally; each one finds its own dependencies beside it ($ORIGIN).
    for lib in pathlib.Path(sys.prefix).glob("lib/python3*/site-packages/cudnn8_compat/nvidia/cudnn/lib"):
        for so in sorted(lib.glob("libcudnn*.so.8")):
            ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)


def whisper_on_gpu():
    """Whether this CTranslate2 build sees a GPU for automatic device selection."""
    import ctranslate2

    return ctranslate2.get_cuda_device_count() > 0


def qa_compute_type():
    """How QA loads Whisper: on the CPU (an AMD GPU, a Mac) in int8. CTranslate2 would turn
    large-v3's float16 into float32 there, which heard a part's takes 1.4-1.6x as slowly,
    flagging the same."""
    return "default" if whisper_on_gpu() else "int8"


def hold_gpu_for_whisper():
    """Wait for the GPU lock (gpulock.py) when Whisper will run on the GPU; on the
    CPU a re-listen needn't queue behind renders and preps."""
    from dubbing.runtime.gpulock import hold_gpu

    if whisper_on_gpu():
        hold_gpu()


def whisper_cpu_threads():
    """Size the automatic CPU pool to the process and its container."""
    available = cpus.available()
    # About one thread per physical core was faster on a full workstation.
    threads = min(available, max(4, available // 2))
    omp = os.environ.get("OMP_NUM_THREADS", "").split(",")[0].strip()
    limit = int(omp) if omp.isdecimal() else 0
    return min(threads, limit) if limit else threads


class WhisperModel(BaseWhisperModel):
    def __init__(self, *args, cpu_threads=0, **kwargs):
        device = args[1] if len(args) > 1 else kwargs.get("device", "auto")
        if not cpu_threads and (device == "cpu" or (device == "auto" and not whisper_on_gpu())):
            cpu_threads = whisper_cpu_threads()
        load_cudnn8()
        super().__init__(*args, cpu_threads=cpu_threads, **kwargs)

    def find_alignment(self, tokenizer, text_tokens, encoder_output, num_frames, median_filter_width=7):
        if not text_tokens:
            return []
        # faster-whisper uses a scalar for ordinary transcription and a list
        # for batched transcription. Preserve one result for each token list.
        frames = [num_frames] * len(text_tokens) if isinstance(num_frames, Integral) else list(num_frames)
        usable = [count >= 2 and bool(tokens) for count, tokens in zip(frames, text_tokens)]
        if len(frames) != len(text_tokens):
            raise ValueError("alignment frame counts must match the token batch")
        if not all(usable):
            LOG.warning("Skipping word alignment for %s empty or sub-two-frame window(s)", usable.count(False))
            if not any(usable):
                return [[] for _ in text_tokens]
            # Empty text produces no word timings in faster-whisper. Padding its
            # already padded encoder window to two frames also keeps older
            # CTranslate2 safe when other rows in the batch still need alignment.
            text_tokens = [tokens if valid else [] for tokens, valid in zip(text_tokens, usable)]
            num_frames = [max(2, count) for count in frames]
        return super().find_alignment(tokenizer, text_tokens, encoder_output, num_frames, median_filter_width)
