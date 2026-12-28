import asyncio
from dataclasses import dataclass
import logging
from typing import Any, Awaitable, Callable

from google import genai
from google.genai import types

from app.core.config import get_settings
from app.tools.store_tools import (
    ToolRuntimeContext,
    execute_gemini_tool,
    get_gemini_tool_declarations,
)

logger = logging.getLogger(__name__)

# Ordered model candidates if the configured default fails due to account access
SUPPORTED_LIVE_MODELS = [
    "gemini-4-live",
    "gemini-3.8-live",
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-preview-12-2025",
]

SUPPORTED_VOICES = [
    {"name": "Kore", "style": "Warm, clear & polite female voice (Recommended for SDZ Foods Products)"},
    {"name": "Aoede", "style": "Friendly, expressive & bright female voice"},
    {"name": "Zephyr", "style": "Soft, polite & helpful female voice"},
    {"name": "Leda", "style": "Crisp & articulate female voice"},
    {"name": "Puck", "style": "Upbeat & conversational"},
    {"name": "Charon", "style": "Calm, steady & reassuring"},
    {"name": "Orus", "style": "Confident & authoritative"},
    {"name": "Fenrir", "style": "Energetic & engaging"},
]


@dataclass
class GeminiLiveCallbacks:
    on_audio_24k: Callable[[bytes], Awaitable[None]]
    on_turn_complete: Callable[[], Awaitable[None]]
    on_interrupted: Callable[[], Awaitable[None]]
    on_input_transcript: Callable[[str], Awaitable[None]]
    on_output_transcript: Callable[[str], Awaitable[None]]
    on_tool_event: Callable[[str, dict[str, Any], dict[str, Any]], Awaitable[None]]
    on_session_error: Callable[[str], Awaitable[None]]
    on_end_call_marker: Callable[[str, str], Awaitable[None]] | None = None
    on_input_transcript_delta: Callable[[str], Awaitable[None]] | None = None
    on_output_transcript_delta: Callable[[str], Awaitable[None]] | None = None


class GeminiLiveSessionRunner:
    """
    Manages a resilient real-time bidirectional Gemini Live API session
    using the official Google GenAI SDK (`client.aio.live.connect`),
    supporting native audio output, server VAD barge-in, tool calls with
    cancellation, sliding-window context compression, and GoAway/session resumption.
    """

    def __init__(
        self,
        model_name: str,
        voice_name: str,
        system_instruction: str,
        tool_ctx: ToolRuntimeContext,
        callbacks: GeminiLiveCallbacks,
        is_outbound: bool = False,
    ) -> None:
        settings = get_settings()
        self.requested_model = model_name or settings.gemini_live_model
        self.active_model = self.requested_model
        self.voice_name = voice_name or settings.gemini_voice_name
        self.system_instruction = system_instruction
        self.tool_ctx = tool_ctx
        self.callbacks = callbacks
        self.is_outbound = is_outbound

        self._client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options={"api_version": settings.gemini_api_version},
        )
        self._session: Any = None
        self._connected_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._send_lock = asyncio.Lock()
        self._resumption_handle: str | None = None
        self._reconnect_requested = asyncio.Event()
        self._runner_task: asyncio.Task[None] | None = None
        self._in_transcript_buf: list[str] = []
        self._out_transcript_buf: list[str] = []
        self._cancelled_tool_ids: set[str] = set()
        self._greeted = False

    def _build_config(self) -> types.LiveConnectConfig:
        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.voice_name
                    )
                )
            ),
            system_instruction=types.Content(
                role="system",
                parts=[types.Part.from_text(text=self.system_instruction)],
            ),
            tools=get_gemini_tool_declarations(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    disabled=False,
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                    prefix_padding_ms=140,
                    silence_duration_ms=650,
                ),
                activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
            ),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            session_resumption=types.SessionResumptionConfig(
                handle=self._resumption_handle
            ),
        )

    def start(self) -> None:
        if self._runner_task is None or self._runner_task.done():
            self._runner_task = asyncio.create_task(
                self._session_supervisor_loop(), name="gemini-live-supervisor"
            )

    async def wait_connected(self, timeout: float = 10.0) -> bool:
        try:
            await asyncio.wait_for(self._connected_event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    async def stop(self) -> None:
        self._stop_event.set()
        self._reconnect_requested.set()
        if self._runner_task and not self._runner_task.done():
            self._runner_task.cancel()
            try:
                await self._runner_task
            except asyncio.CancelledError:
                pass
        await self._flush_transcript_buffers()

    async def send_audio_pcm16(self, pcm16_16khz: bytes) -> None:
        if not pcm16_16khz or self._stop_event.is_set() or self._session is None:
            return
        async with self._send_lock:
            if self._session is None:
                return
            try:
                await self._session.send_realtime_input(
                    audio=types.Blob(data=pcm16_16khz, mime_type="audio/pcm;rate=16000")
                )
            except Exception as exc:
                logger.warning("Gemini send_realtime_input error: %s", exc)

    async def send_text_prompt(self, text: str) -> None:
        if not text or self._session is None:
            return
        async with self._send_lock:
            if self._session is None:
                return
            await self._session.send_client_content(
                turns=types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=text)],
                ),
                turn_complete=True,
            )

    @staticmethod
    def _clean_output_text(raw_text: str) -> tuple[str, bool]:
        """Strip end-of-call markers before displaying/persisting assistant speech."""
        saw_end_marker = "[end_call]" in raw_text.lower()
        clean_text = (
            raw_text.replace("[END_CALL]", "")
            .replace("[end_call]", "")
            .strip()
        )
        return clean_text, saw_end_marker

    async def _flush_input_buffer(self) -> None:
        if self._in_transcript_buf:
            text = "".join(self._in_transcript_buf).strip()
            self._in_transcript_buf.clear()
            if text:
                await self.callbacks.on_input_transcript(text)

    async def _flush_output_buffer(self) -> None:
        if self._out_transcript_buf:
            raw_text = "".join(self._out_transcript_buf).strip()
            self._out_transcript_buf.clear()
            clean_text, saw_end_marker = self._clean_output_text(raw_text)
            if clean_text:
                await self.callbacks.on_output_transcript(clean_text)
            if saw_end_marker and self.callbacks.on_end_call_marker is not None:
                await self.callbacks.on_end_call_marker(
                    "ai_completed", "AI emitted [END_CALL] marker"
                )

    async def _flush_transcript_buffers(self) -> None:
        await self._flush_input_buffer()
        await self._flush_output_buffer()

    async def _session_supervisor_loop(self) -> None:
        candidates = [self.requested_model] + [
            m for m in SUPPORTED_LIVE_MODELS if m != self.requested_model
        ]
        model_idx = 0
        consecutive_failures = 0

        while not self._stop_event.is_set():
            model_to_try = candidates[min(model_idx, len(candidates) - 1)]
            self._reconnect_requested.clear()
            try:
                config = self._build_config()
                logger.info(
                    "Connecting Gemini Live session model=%s voice=%s resume=%s",
                    model_to_try,
                    self.voice_name,
                    bool(self._resumption_handle),
                )
                async with self._client.aio.live.connect(
                    model=model_to_try, config=config
                ) as session:
                    self._session = session
                    self.active_model = model_to_try
                    consecutive_failures = 0
                    self._connected_event.set()

                    if not self._greeted:
                        self._greeted = True
                        if self.is_outbound:
                            await self.send_text_prompt(
                                "The customer has just answered our outgoing phone call. "
                                "Immediately speak your exact Outbound Opening greeting from Section 2A/2 word-for-word "
                                "in warm, natural Indian Hindi/Hinglish."
                            )
                        else:
                            await self.send_text_prompt(
                                "A customer has just connected on the phone call. "
                                "Immediately speak your exact Opening greeting from Section 2 word-for-word "
                                "in warm, natural Indian Hindi/Hinglish."
                            )

                    await self._receive_loop(session)

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                consecutive_failures += 1
                err_str = str(exc)
                logger.error("Gemini Live error (%s): %s", model_to_try, err_str)

                # If initial connection failed due to model unavailability/unsupported model, advance fallback
                if not self._connected_event.is_set() and model_idx + 1 < len(candidates):
                    model_idx += 1
                    continue

                if consecutive_failures >= 3:
                    await self.callbacks.on_session_error(err_str)
                    break
                await asyncio.sleep(min(2.0 * consecutive_failures, 5.0))
            finally:
                self._session = None

            if not self._reconnect_requested.is_set() and self._stop_event.is_set():
                break

    async def _receive_loop(self, session: Any) -> None:
        async for message in session.receive():
            if self._stop_event.is_set():
                break

            if getattr(message, "session_resumption_update", None):
                upd = message.session_resumption_update
                if getattr(upd, "resumable", False) and getattr(upd, "new_handle", None):
                    self._resumption_handle = upd.new_handle

            if getattr(message, "go_away", None):
                logger.info(
                    "Gemini GoAway received (time_left=%s), scheduling seamless resume",
                    getattr(message.go_away, "time_left", None),
                )
                self._reconnect_requested.set()
                break

            if getattr(message, "tool_call_cancellation", None):
                ids = getattr(message.tool_call_cancellation, "ids", None) or []
                self._cancelled_tool_ids.update(str(i) for i in ids)

            if getattr(message, "tool_call", None):
                asyncio.create_task(
                    self._handle_tool_calls(session, message.tool_call.function_calls or [])
                )

            server_content = getattr(message, "server_content", None)
            if not server_content:
                continue

            if getattr(server_content, "interrupted", False):
                await self._flush_transcript_buffers()
                await self.callbacks.on_interrupted()

            in_tx = getattr(server_content, "input_transcription", None)
            if in_tx and getattr(in_tx, "text", None):
                self._in_transcript_buf.append(in_tx.text)
                if self.callbacks.on_input_transcript_delta is not None:
                    partial_in = "".join(self._in_transcript_buf).strip()
                    if partial_in:
                        await self.callbacks.on_input_transcript_delta(partial_in)
            if in_tx and getattr(in_tx, "finished", False):
                await self._flush_input_buffer()

            out_tx = getattr(server_content, "output_transcription", None)
            if out_tx and getattr(out_tx, "text", None):
                # Finalize caller's input turn before assistant text starts so UI order stays crisp
                if self._in_transcript_buf:
                    await self._flush_input_buffer()
                self._out_transcript_buf.append(out_tx.text)
                if self.callbacks.on_output_transcript_delta is not None:
                    clean_partial, _ = self._clean_output_text("".join(self._out_transcript_buf))
                    if clean_partial:
                        await self.callbacks.on_output_transcript_delta(clean_partial)

            model_turn = getattr(server_content, "model_turn", None)
            if model_turn and getattr(model_turn, "parts", None):
                for part in model_turn.parts:
                    inline_data = getattr(part, "inline_data", None)
                    if inline_data and getattr(inline_data, "data", None):
                        await self.callbacks.on_audio_24k(inline_data.data)

            if getattr(server_content, "turn_complete", False):
                await self._flush_transcript_buffers()
                await self.callbacks.on_turn_complete()

    async def _handle_tool_calls(self, session: Any, function_calls: list[Any]) -> None:
        responses: list[types.FunctionResponse] = []
        for call in function_calls:
            call_id = str(getattr(call, "id", "") or "")
            name = str(getattr(call, "name", "") or "")
            args = dict(getattr(call, "args", None) or {})
            if call_id and call_id in self._cancelled_tool_ids:
                logger.info("Skipping cancelled tool call %s (%s)", name, call_id)
                continue
            try:
                result = await execute_gemini_tool(name, args, self.tool_ctx)
            except Exception as exc:
                logger.exception("Tool execution error for %s", name)
                result = {"error": str(exc)}

            await self.callbacks.on_tool_event(name, args, result)
            if call_id and call_id in self._cancelled_tool_ids:
                continue
            responses.append(
                types.FunctionResponse(
                    name=name,
                    id=call_id or None,
                    response={"result": result},
                )
            )

        if responses and not self._stop_event.is_set():
            async with self._send_lock:
                if self._session is session:
                    try:
                        await session.send_tool_response(function_responses=responses)
                    except Exception as exc:
                        logger.warning("Failed sending tool_response: %s", exc)


async def probe_gemini_connection() -> dict[str, Any]:
    """Verify Gemini API key and check availability of configured Live & summary models."""
    settings = get_settings()
    if not settings.gemini_api_key:
        return {
            "configured": False,
            "connected": False,
            "model": settings.gemini_live_model,
            "status": "missing_api_key",
            "message": "GEMINI_API_KEY is not set in environment.",
        }
    try:
        client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options={"api_version": settings.gemini_api_version},
        )
        models_iter = await asyncio.to_thread(lambda: list(client.models.list()))
        names = [getattr(m, "name", "") for m in models_iter]
        short_names = {n.split("/")[-1] for n in names}
        live_supported = any(
            settings.gemini_live_model in n or n.endswith(settings.gemini_live_model)
            for n in short_names
        )
        return {
            "configured": True,
            "connected": True,
            "model": settings.gemini_live_model,
            "live_model_listed": live_supported,
            "available_live_candidates": [m for m in SUPPORTED_LIVE_MODELS if m in short_names],
            "status": "connected",
            "message": "Gemini API authenticated and reachable.",
        }
    except Exception as exc:
        return {
            "configured": True,
            "connected": False,
            "model": settings.gemini_live_model,
            "status": "connection_error",
            "message": str(exc),
        }
