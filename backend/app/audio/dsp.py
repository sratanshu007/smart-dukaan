from dataclasses import dataclass
import math
import time
from typing import Literal

import numpy as np

# ---------------------------------------------------------------------------
# ITU-T G.711 mu-law codec (zero audioop dependency; works on Python 3.11-3.14+)
# ---------------------------------------------------------------------------
_ULAW_BIAS = 0x84
_ULAW_CLIP = 32635

_SEG_END = np.array([0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF, 0x3FFF, 0x7FFF], dtype=np.int32)


def _build_ulaw_decode_table() -> np.ndarray:
    table = np.zeros(256, dtype=np.int16)
    for u_val in range(256):
        val = (~u_val) & 0xFF
        sign = val & 0x80
        exponent = (val >> 4) & 0x07
        mantissa = val & 0x0F
        sample = ((mantissa << 3) + _ULAW_BIAS) << exponent
        sample -= _ULAW_BIAS
        table[u_val] = -sample if sign else sample
    return table


_ULAW_DECODE_TABLE = _build_ulaw_decode_table()


def ulaw_to_pcm16(ulaw_bytes: bytes) -> bytes:
    """Decode ITU-T G.711 mu-law bytes into 16-bit signed little-endian PCM."""
    if not ulaw_bytes:
        return b""
    idx = np.frombuffer(ulaw_bytes, dtype=np.uint8)
    pcm = _ULAW_DECODE_TABLE[idx]
    return pcm.astype("<i2", copy=False).tobytes()


def pcm16_to_ulaw(pcm_bytes: bytes) -> bytes:
    """Encode 16-bit signed little-endian PCM into ITU-T G.711 mu-law bytes."""
    if not pcm_bytes:
        return b""
    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable_len == 0:
        return b""
    samples = np.frombuffer(pcm_bytes[:usable_len], dtype="<i2").astype(np.int32)

    sign = np.where(samples < 0, 0x80, 0x00)
    magnitude = np.abs(samples)
    magnitude = np.minimum(magnitude, _ULAW_CLIP) + _ULAW_BIAS

    # Find segment (0..7)
    seg = np.zeros_like(magnitude)
    for s_idx, thresh in enumerate(_SEG_END):
        seg = np.where(magnitude > thresh, s_idx + 1, seg)
    seg = np.minimum(seg, 7)

    mantissa = (magnitude >> (seg + 3)) & 0x0F
    ulaw = (~(sign | (seg << 4) | mantissa)) & 0xFF
    return ulaw.astype(np.uint8).tobytes()


# ---------------------------------------------------------------------------
# Anti-aliased Kaiser-windowed FIR Polyphase Resampling (stateful across chunks)
# ---------------------------------------------------------------------------
def _design_lowpass_fir(num_taps: int, cutoff_ratio: float, beta: float = 6.5) -> np.ndarray:
    """Design a unity-DC-gain zero-phase windowed sinc FIR lowpass filter."""
    n = np.arange(num_taps) - (num_taps - 1) / 2.0
    h = np.sinc(2.0 * cutoff_ratio * n)
    w = np.kaiser(num_taps, beta)
    kernel = h * w
    kernel /= np.sum(kernel)
    return kernel.astype(np.float64)


# 8kHz -> 16kHz: upsample L=2, cutoff at 0.22 of 16kHz Nyquist (3.52kHz)
_FIR_8K_TO_16K = _design_lowpass_fir(33, 0.22) * 2.0
# 24kHz -> 16kHz: L=2, M=3 (48kHz intermediate), cutoff at 7.2kHz / 48kHz = 0.15
_FIR_24K_TO_16K = _design_lowpass_fir(49, 0.15) * 2.0
# 24kHz -> 8kHz: decimate M=3, cutoff at 3.5kHz / 24kHz = 0.145
_FIR_24K_TO_8K = _design_lowpass_fir(49, 0.145)


class StatefulPolyphaseResampler:
    """
    Stateful rational resampler (L / M) preserving filter tail across streamed
    chunks so continuous voice output never clicks at packet boundaries.
    """

    def __init__(self, up: int, down: int, kernel: np.ndarray) -> None:
        self.up = up
        self.down = down
        self.kernel = kernel
        self.tail = np.zeros(len(kernel) - 1, dtype=np.float64)
        self.phase_offset = 0

    def reset(self) -> None:
        self.tail.fill(0.0)
        self.phase_offset = 0

    def process(self, pcm16_le: bytes) -> bytes:
        if not pcm16_le:
            return b""
        usable = len(pcm16_le) - (len(pcm16_le) % 2)
        if usable == 0:
            return b""
        x = np.frombuffer(pcm16_le[:usable], dtype="<i2").astype(np.float64)
        if x.size == 0:
            return b""

        if self.up > 1:
            up_sig = np.zeros(x.size * self.up, dtype=np.float64)
            up_sig[:: self.up] = x
        else:
            up_sig = x

        # Prepend prior tail so convolution is seamless across chunks
        padded = np.concatenate([self.tail, up_sig])
        conv = np.convolve(padded, self.kernel, mode="valid")

        # Update tail for next chunk
        tail_len = len(self.kernel) - 1
        self.tail = padded[-tail_len:].copy()

        if conv.size == 0:
            return b""

        indices = np.arange(self.phase_offset, conv.size, self.down)
        if indices.size == 0:
            self.phase_offset = self.phase_offset - conv.size
            return b""
        out = conv[indices]
        self.phase_offset = (indices[-1] + self.down) - conv.size

        clipped = np.clip(np.rint(out), -32768, 32767).astype("<i2")
        return clipped.tobytes()


def swap_pcm16_endianness(pcm_bytes: bytes) -> bytes:
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable == 0:
        return b""
    arr = np.frombuffer(pcm_bytes[:usable], dtype=">i2")
    return arr.astype("<i2").tobytes()


def compute_rms_dbfs(pcm16_le: bytes) -> float:
    usable = len(pcm16_le) - (len(pcm16_le) % 2)
    if usable == 0:
        return -96.0
    samples = np.frombuffer(pcm16_le[:usable], dtype="<i2").astype(np.float64)
    rms = float(np.sqrt(np.mean(samples * samples)))
    if rms < 1.0:
        return -96.0
    return 20.0 * math.log10(rms / 32768.0)


class AdaptiveEnergyVAD:
    """
    Lightweight telephony Voice Activity & Noise Floor tracker.
    Used for echo-aware barge-in monitoring, silence detection, and noise gating.
    """

    def __init__(self, speech_margin_db: float = 10.0, min_speech_dbfs: float = -42.0) -> None:
        self.noise_floor_db = -58.0
        self.speech_margin_db = speech_margin_db
        self.min_speech_dbfs = min_speech_dbfs
        self.last_speech_ts = time.monotonic()
        self.speech_frames_streak = 0

    def observe(self, pcm16_le: bytes, ai_speaking: bool = False) -> tuple[bool, float]:
        dbfs = compute_rms_dbfs(pcm16_le)
        # Higher threshold while AI speaks to resist handset acoustic echo
        echo_guard = 7.0 if ai_speaking else 0.0
        threshold = max(self.min_speech_dbfs + echo_guard, self.noise_floor_db + self.speech_margin_db + echo_guard)
        is_speech = dbfs > threshold
        if is_speech:
            self.speech_frames_streak += 1
            self.last_speech_ts = time.monotonic()
        else:
            self.speech_frames_streak = 0
            # Slowly adapt noise floor downward or slightly upward on quiet frames
            if dbfs > -90.0:
                self.noise_floor_db = 0.96 * self.noise_floor_db + 0.04 * min(dbfs, -38.0)
        return is_speech, dbfs

    def seconds_since_speech(self) -> float:
        return max(0.0, time.monotonic() - self.last_speech_ts)


@dataclass
class PlivoAudioSpec:
    codec: Literal["l16", "mulaw"]
    sample_rate: int
    content_type_header: str
    endianness: Literal["little", "big"] = "little"


def parse_plivo_content_type(
    content_type: str, endianness: str = "little"
) -> PlivoAudioSpec:
    ct = (content_type or "audio/x-l16;rate=16000").strip().lower()
    rate = 16000 if "16000" in ct else 8000
    if "mulaw" in ct or "pcmu" in ct:
        return PlivoAudioSpec(
            codec="mulaw",
            sample_rate=8000,
            content_type_header="audio/x-mulaw",
            endianness="little",
        )
    return PlivoAudioSpec(
        codec="l16",
        sample_rate=rate,
        content_type_header="audio/x-l16",
        endianness="big" if endianness == "big" else "little",
    )


class AudioBridgeTranscoder:
    """
    Bidirectional real-time audio transcoder between Plivo Audio Streaming
    and Google Gemini Live API (16kHz PCM16 LE input / 24kHz PCM16 LE output).
    """

    def __init__(self, content_type: str, l16_endianness: str = "little") -> None:
        self.spec = parse_plivo_content_type(content_type, l16_endianness)
        self._in_8_to_16 = StatefulPolyphaseResampler(2, 1, _FIR_8K_TO_16K)
        self._out_24_to_16 = StatefulPolyphaseResampler(2, 3, _FIR_24K_TO_16K)
        self._out_24_to_8 = StatefulPolyphaseResampler(1, 3, _FIR_24K_TO_8K)

    def reset_outbound(self) -> None:
        self._out_24_to_16.reset()
        self._out_24_to_8.reset()

    def plivo_to_gemini_pcm16(self, payload: bytes) -> bytes:
        """Convert incoming Plivo frame bytes to Gemini's 16kHz PCM16 LE."""
        if not payload:
            return b""
        if self.spec.codec == "mulaw":
            pcm8k = ulaw_to_pcm16(payload)
            return self._in_8_to_16.process(pcm8k)

        pcm = (
            swap_pcm16_endianness(payload)
            if self.spec.endianness == "big"
            else payload
        )
        if self.spec.sample_rate == 8000:
            return self._in_8_to_16.process(pcm)
        # Ensure even byte alignment
        usable = len(pcm) - (len(pcm) % 2)
        return pcm[:usable]

    def gemini_pcm24k_to_plivo(self, pcm24k_le: bytes) -> bytes:
        """Convert Gemini's 24kHz PCM16 LE output to Plivo's negotiated stream codec."""
        if not pcm24k_le:
            return b""
        if self.spec.codec == "mulaw":
            pcm8k = self._out_24_to_8.process(pcm24k_le)
            return pcm16_to_ulaw(pcm8k)
        if self.spec.sample_rate == 8000:
            pcm8k = self._out_24_to_8.process(pcm24k_le)
            return (
                swap_pcm16_endianness(pcm8k)
                if self.spec.endianness == "big"
                else pcm8k
            )
        pcm16k = self._out_24_to_16.process(pcm24k_le)
        return (
            swap_pcm16_endianness(pcm16k)
            if self.spec.endianness == "big"
            else pcm16k
        )
