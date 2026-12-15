import asyncio
import json
import math
import struct

import numpy as np

from app.audio.dsp import (
    AdaptiveEnergyVAD,
    AudioBridgeTranscoder,
    compute_rms_dbfs,
    parse_plivo_content_type,
    pcm16_to_ulaw,
    ulaw_to_pcm16,
)
from app.audio.jitter import OutboundAudioPacer


def _sine_pcm16(freq_hz: float, sample_rate: int, duration_s: float, amp: int = 12000) -> bytes:
    n = int(sample_rate * duration_s)
    t = np.arange(n, dtype=np.float64) / sample_rate
    wave = np.rint(amp * np.sin(2.0 * math.pi * freq_hz * t)).astype("<i2")
    return wave.tobytes()


def test_ulaw_roundtrip_fidelity() -> None:
    pcm_in = _sine_pcm16(1000.0, 8000, 0.1, amp=14000)
    ulaw = pcm16_to_ulaw(pcm_in)
    assert len(ulaw) == len(pcm_in) // 2

    pcm_out = ulaw_to_pcm16(ulaw)
    assert len(pcm_out) == len(pcm_in)

    in_arr = np.frombuffer(pcm_in, dtype="<i2").astype(np.float64)
    out_arr = np.frombuffer(pcm_out, dtype="<i2").astype(np.float64)
    snr_db = 10.0 * math.log10(np.sum(in_arr**2) / np.sum((in_arr - out_arr) ** 2))
    assert snr_db > 30.0


def test_polyphase_resampler_24k_to_16k_and_8k() -> None:
    transcoder_l16 = AudioBridgeTranscoder("audio/x-l16;rate=16000")
    pcm24k = _sine_pcm16(800.0, 24000, 0.2, amp=10000)
    # Process in streamed chunks to confirm stateful continuity
    out_chunks = [
        transcoder_l16.gemini_pcm24k_to_plivo(pcm24k[i : i + 960])
        for i in range(0, len(pcm24k), 960)
    ]
    out_16k = b"".join(out_chunks)
    expected_samples = int(24000 * 0.2 * 16000 / 24000)
    actual_samples = len(out_16k) // 2
    assert abs(actual_samples - expected_samples) <= 4
    assert compute_rms_dbfs(out_16k) > -20.0

    transcoder_ulaw = AudioBridgeTranscoder("audio/x-mulaw;rate=8000")
    out_ulaw = transcoder_ulaw.gemini_pcm24k_to_plivo(pcm24k)
    expected_ulaw_bytes = int(24000 * 0.2 / 3)
    assert abs(len(out_ulaw) - expected_ulaw_bytes) <= 4


def test_plivo_to_gemini_8k_mulaw_upsample() -> None:
    transcoder = AudioBridgeTranscoder("audio/x-mulaw;rate=8000")
    pcm8k = _sine_pcm16(600.0, 8000, 0.1, amp=10000)
    ulaw = pcm16_to_ulaw(pcm8k)
    pcm16k = transcoder.plivo_to_gemini_pcm16(ulaw)
    assert abs(len(pcm16k) - len(pcm8k) * 2) <= 4


def test_adaptive_vad_and_echo_guard() -> None:
    vad = AdaptiveEnergyVAD()
    quiet = b"\x00\x00" * 320
    is_speech, db_q = vad.observe(quiet, ai_speaking=False)
    assert not is_speech
    assert db_q < -60.0

    loud = _sine_pcm16(440.0, 16000, 0.04, amp=9000)
    is_speech_loud, db_l = vad.observe(loud, ai_speaking=False)
    assert is_speech_loud
    assert db_l > -20.0


async def test_outbound_pacer_framing_and_barge_in_clear() -> None:
    sent_messages: list[dict] = []

    async def fake_send(raw: str) -> None:
        sent_messages.append(json.loads(raw))

    spec = parse_plivo_content_type("audio/x-l16;rate=16000")
    pacer = OutboundAudioPacer(spec, fake_send, frame_ms=40)
    pacer.set_stream_id("stream-xyz")
    pacer.start()

    # Enqueue 120ms of audio (3 frames of 1280 bytes at 16kHz PCM16)
    audio = struct.pack("<" + "h" * 1920, *([500] * 1920))
    await pacer.enqueue_audio(audio)
    await asyncio.sleep(0.06)
    await pacer.clear_and_interrupt()
    await pacer.stop()

    play_events = [m for m in sent_messages if m["event"] == "playAudio"]
    clear_events = [m for m in sent_messages if m["event"] == "clearAudio"]
    assert len(play_events) >= 1
    assert play_events[0]["media"]["contentType"] == "audio/x-l16"
    assert play_events[0]["media"]["sampleRate"] == 16000
    assert len(clear_events) == 1
    assert clear_events[0]["streamId"] == "stream-xyz"
