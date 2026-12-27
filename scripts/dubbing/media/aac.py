"""Stereo AAC packets one at a time: decode and encode them, look into one, fill it up to a size.

An AAC-LC packet holds 2048 windowed samples. Its first half adds up with the packet before it and its second
with the next, so packets can be exchanged alone where old and new carry the same sound in the same window.
"""

import subprocess
import tempfile
from pathlib import Path

import numpy as np

RATE, SAMPLES = 48000, 1024  # samples a second of the tracks media.py assemble makes, and new ones in a packet
PAIR, FILL, END = "001", "110", "111"  # the bits that open a channel pair and a fill element, and that end a packet


def ffmpeg(*args, data):
    cmd = ["ffmpeg", "-v", "error", *map(str, args)]
    return subprocess.run(cmd, input=data, capture_output=True, check=True).stdout


def adts(packets):
    """The packets as a stream that needs no container: AAC-LC, 48 kHz, two channels."""
    out = bytearray()
    for packet in packets:
        size = len(packet) + 7
        out += bytes([0xFF, 0xF1, 0x4C, 0x80 | size >> 11, size >> 3 & 0xFF, (size & 7) << 5 | 0x1F, 0xFC]) + packet
    return bytes(out)


def split(stream):
    """The packets of such a stream."""
    out, at = [], 0
    while at < len(stream):
        head = 7 if stream[at + 1] & 1 else 9  # 9 with a checksum
        size = (stream[at + 3] & 3) << 11 | stream[at + 4] << 3 | stream[at + 5] >> 5
        if stream[at] != 0xFF or stream[at + 6] & 3 or size <= head:
            raise ValueError("not a stream of single AAC packets")
        out.append(stream[at + head : at + size])
        at += size
    return out


def decode(packets):
    """The sound of consecutive packets, 1024 samples each (samples x channels). The first ones lack what the
    packet before them holds."""
    raw = ffmpeg("-f", "aac", "-i", "-", "-f", "f32le", "-ac", 2, "-", data=adts(packets))
    out = np.frombuffer(raw, "<f4").reshape(-1, 2).astype(np.float64)
    if len(out) != SAMPLES * len(packets):
        raise ValueError(f"{len(packets)} AAC packets decode to {len(out)} samples")
    return out


def encode(sound, rates):
    """The packets for a sound at each of several bit rates (kb/s): the n-th decodes to its n-th 1024 samples."""
    with tempfile.TemporaryDirectory() as folder:
        files = {kbps: Path(folder) / f"{kbps}.aac" for kbps in rates}
        outputs = [arg for kbps, path in files.items() for arg in
                   ("-c:a", "aac", "-b:a", f"{kbps}k", "-flags", "+bitexact", "-f", "adts", path)]  # fmt: skip
        ffmpeg("-f", "f32le", "-ar", RATE, "-ac", 2, "-i", "-", *outputs, data=sound.astype("<f4").tobytes())
        return {kbps: split(path.read_bytes())[1:] for kbps, path in files.items()}  # the first is the lead-in


def bits(packet):
    return f"{int.from_bytes(packet, 'big'):0{8 * len(packet)}b}"


def window(packet):
    """(sequence, shape) of a packet's window, or None when its channels have one each."""
    said, at = bits(packet[:300]), 0
    while said[at : at + 3] == FILL:  # ffmpeg writes its name before the sound of every 256th packet
        count, at = int(said[at + 3 : at + 7], 2), at + 7
        if count == 15:
            count, at = 14 + int(said[at : at + 8], 2), at + 8
        at += 8 * count
    if said[at : at + 3] != PAIR:
        raise ValueError("an AAC packet that doesn't open with a pair of channels")
    return (int(said[at + 9 : at + 11], 2), int(said[at + 11])) if said[at + 7] == "1" else None


def filled(packet, size):
    """The same packet at exactly `size` bytes, with fill elements before its end, or None if it is longer."""
    said = bits(packet)
    end = said.rindex("1") - 2  # only zeros follow the three ones of the end
    room = 8 * size - end - 3
    if room < 0:
        return None
    out = [said[:end]]
    while room >= 7:
        count = min((room - 15) // 8, 269) if room >= 15 + 8 * 15 else min((room - 7) // 8, 14)
        length = f"{count:04b}" if count < 15 else f"1111{count - 14:08b}"
        out.append(FILL + length + ("0" * 8 + "10100101" * (count - 1) if count else ""))  # as the standard fills
        room -= len(out[-1])
    out.append(END + "0" * room)
    return int("".join(out), 2).to_bytes(size, "big")
