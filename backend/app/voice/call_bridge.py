import asyncio
import base64
from datetime import datetime, timezone
import json
import logging
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.audio.dsp import AdaptiveEnergyVAD, AudioBridgeTranscoder
from app.audio.jitter import OutboundAudioPacer
from app.core.config import get_settings
from app.core.redis_client import state_store
from app.db.base import AsyncSessionLocal
from app.db.models import (
    CallbackRequest,
    CallSession,
    CallTranscriptTurn,
    CustomerEnquiry,
    StoreSetting,
)
from app.services.catalogue import build_prompt_product_list_text
from app.services.document_extractor import sync_document_contact_for_session
from app.services.notifications import enqueue_and_dispatch_owner_notifications
from app.services.plivo_service import hangup_live_call, transfer_live_call
from app.services.summary_service import finalize_call_session
from app.tools.store_tools import ToolRuntimeContext
from app.voice.gemini_live import GeminiLiveCallbacks, GeminiLiveSessionRunner
from app.voice.prompts import build_smart_dukaan_system_instruction

logger = logging.getLogger(__name__)


class PlivoGeminiCallBridge:
    """
    Real-time bidirectional voice bridge between Plivo Media Stream WebSocket
    and Google Gemini Live API native audio session.
    """

    def __init__(
        self,
        websocket: WebSocket,
        call_uuid: str,
        caller_number: str,
        called_number: str,
        direction: str = "inbound",
        outbound_call_id: int | None = None,
        is_diagnostic: bool = False,
    ) -> None:
        self.ws = websocket
        self.call_uuid = call_uuid
        self.caller_number = caller_number
        self.called_number = called_number
        self.direction = (direction or "inbound").lower()
        self.outbound_call_id = outbound_call_id
        self.is_diagnostic = is_diagnostic
        self.customer_phone = (
            self.called_number if self.direction == "outbound" else self.caller_number
        )

        self.settings = get_settings()
        self.transcoder = AudioBridgeTranscoder(
            self.settings.plivo_stream_content_type,
            self.settings.plivo_l16_endianness,
        )
        self.vad = AdaptiveEnergyVAD()
        self.pacer = OutboundAudioPacer(
            self.transcoder.spec,
            send_text=self._safe_ws_send_text,
            frame_ms=40,
        )

        self.call_session_id: int | None = None
        self.stream_id: str | None = None
        self.gemini: GeminiLiveSessionRunner | None = None
        self._transfer_requested = False
        self._end_call_requested = False
        self._end_call_task: asyncio.Task[None] | None = None
        self._turn_complete_event = asyncio.Event()
        self._closed = False
        self._last_silence_prompt_at = 0.0
        self._call_started_monotonic = time.monotonic()
        self._warned_two_min = False
        self._silence_task: asyncio.Task[None] | None = None
        self._ws_send_lock = asyncio.Lock()

    async def _safe_ws_send_text(self, text: str) -> None:
        if self._closed:
            return
        async with self._ws_send_lock:
            if not self._closed:
                await self.ws.send_text(text)

    async def _ensure_call_session(self) -> tuple[CallSession, StoreSetting | None, str]:
        async with AsyncSessionLocal() as db:
            store = await db.get(StoreSetting, 1)
            product_list_text = await build_prompt_product_list_text(db, store=store)
            session: CallSession | None = None
            if self.outbound_call_id is not None:
                session = await db.get(CallSession, self.outbound_call_id)
            if session is None:
                res = await db.execute(
                    select(CallSession).where(CallSession.call_uuid == self.call_uuid)
                )
                session = res.scalar_one_or_none()
            if session is None:
                effective_dir = "diagnostic" if self.is_diagnostic else self.direction
                cust_phone = (
                    (self.called_number or "Unknown")
                    if effective_dir == "outbound"
                    else (self.caller_number or "Unknown")
                )
                session = CallSession(
                    call_uuid=self.call_uuid,
                    caller_number=self.caller_number or "Unknown",
                    called_number=self.called_number or self.settings.plivo_phone_number,
                    customer_phone=cust_phone,
                    direction=effective_dir,
                    status="in_progress",
                    answered_at=datetime.now(timezone.utc),
                    recording_consent_announced=bool(
                        store.recording_notice_enabled if store else True
                    ),
                    gemini_model_used=store.gemini_model if store else self.settings.gemini_live_model,
                )
                db.add(session)
            else:
                if self.call_uuid and session.call_uuid != self.call_uuid:
                    session.call_uuid = self.call_uuid
                session.status = "in_progress"
                if session.answered_at is None:
                    session.answered_at = datetime.now(timezone.utc)
                if not session.customer_phone:
                    session.customer_phone = (
                        session.called_number
                        if session.direction == "outbound"
                        else session.caller_number
                    )
                session.recording_consent_announced = bool(
                    store.recording_notice_enabled if store else True
                )
            await db.commit()
            await db.refresh(session)
            await sync_document_contact_for_session(db, session)
            self.call_session_id = session.id
            self.call_uuid = session.call_uuid
            self.direction = session.direction
            self.customer_phone = session.customer_phone or self.customer_phone

            await state_store.set_json(
                f"active_call:{self.call_uuid}",
                {
                    "call_session_id": session.id,
                    "call_uuid": self.call_uuid,
                    "caller_number": session.caller_number,
                    "customer_phone": self.customer_phone,
                    "direction": session.direction,
                    "status": session.status,
                    "started_at": session.started_at.isoformat(),
                },
                ttl_seconds=3600,
            )
            await state_store.publish_event(
                "call_started",
                {
                    "call_session_id": session.id,
                    "call_uuid": self.call_uuid,
                    "caller_number": session.caller_number,
                    "customer_phone": self.customer_phone,
                    "customer_name": session.customer_name or "",
                    "direction": session.direction,
                    "status": session.status,
                },
            )
            return session, store, product_list_text

    async def _publish_transcript_delta(self, speaker: str, text: str) -> None:
        """Broadcast live partial speech immediately without waiting for DB turn completion."""
        if not self.call_session_id or not text:
            return
        await state_store.publish_event(
            "transcript_delta",
            {
                "call_session_id": self.call_session_id,
                "call_uuid": self.call_uuid,
                "speaker": speaker,
                "text": text,
            },
        )

    async def _append_turn(
        self,
        speaker: str,
        text: str,
        tool_name: str | None = None,
        tool_payload: dict[str, Any] | None = None,
    ) -> None:
        if not self.call_session_id or not text:
            return
        async with AsyncSessionLocal() as db:
            turn = CallTranscriptTurn(
                call_session_id=self.call_session_id,
                speaker=speaker,
                text=text,
                tool_name=tool_name,
                tool_payload=tool_payload,
            )
            db.add(turn)
            if speaker == "tool":
                sess = await db.get(CallSession, self.call_session_id)
                if sess:
                    sess.tool_calls_count += 1
            await db.commit()
            await db.refresh(turn)

        await state_store.publish_event(
            "transcript_turn",
            {
                "id": turn.id,
                "call_session_id": self.call_session_id,
                "call_uuid": self.call_uuid,
                "speaker": speaker,
                "text": text,
                "tool_name": tool_name,
                "tool_payload": tool_payload,
                "timestamp": turn.timestamp.isoformat() if turn.timestamp else None,
            },
        )

    async def _handle_gemini_audio(self, pcm24k: bytes) -> None:
        self._turn_complete_event.clear()
        converted = self.transcoder.gemini_pcm24k_to_plivo(pcm24k)
        if converted:
            await self.pacer.enqueue_audio(converted)

    async def _handle_gemini_turn_complete(self) -> None:
        await self.pacer.flush_remainder()
        self.transcoder.reset_outbound()
        self._turn_complete_event.set()

    async def _handle_gemini_interrupted(self) -> None:
        self.transcoder.reset_outbound()
        await self.pacer.clear_and_interrupt()
        await state_store.publish_event(
            "barge_in",
            {"call_uuid": self.call_uuid, "call_session_id": self.call_session_id},
        )

    async def _handle_tool_event(
        self, name: str, args: dict[str, Any], result: dict[str, Any]
    ) -> None:
        await self._append_turn(
            "tool",
            f"Called {name}",
            tool_name=name,
            tool_payload={"args": args, "result": result},
        )

    async def _handle_transfer_request(
        self, reason: str, urgency: str, summary: str
    ) -> dict[str, Any]:
        """
        Attempt a real live Plivo call transfer to the configured manager.
        Truthfully returns 'unavailable' or 'failed' if manager or Plivo transfer
        cannot proceed — never claims transfer succeeded when it did not.
        """
        async with AsyncSessionLocal() as db:
            store = await db.get(StoreSetting, 1)
            manager_available = store.manager_available if store else True
            manager_phone = (
                (store.manager_phone if store and store.manager_phone else "")
                or self.settings.manager_phone_number
            )

        if self.is_diagnostic:
            return {
                "status": "unavailable",
                "transferred": False,
                "message": "Diagnostic audio stream has no PSTN leg to transfer. Offer callback scheduling instead.",
            }

        if not manager_available or not manager_phone:
            async with AsyncSessionLocal() as db:
                sess = await db.get(CallSession, self.call_session_id) if self.call_session_id else None
                if sess:
                    sess.transfer_status = "unavailable"
                    await db.commit()
            return {
                "status": "unavailable",
                "transferred": False,
                "message": "Human manager is currently unavailable for live transfer. Call request_manager_callback now and tell the customer honestly.",
            }

        if not self.settings.plivo_auth_id or not self.settings.plivo_auth_token:
            return {
                "status": "unavailable",
                "transferred": False,
                "message": "Live transfer is unavailable right now. Record customer details via request_manager_callback or log_customer_complaint and inform them politely.",
            }

        self._transfer_requested = True
        asyncio.create_task(
            self._execute_delayed_plivo_transfer(manager_phone, reason, urgency, summary),
            name=f"plivo-transfer-{self.call_uuid}",
        )
        return {
            "status": "transfer_initiated",
            "transferred": True,
            "target_manager": manager_phone,
            "instruction": (
                "Politely tell the customer in Hindi/Hinglish: 'Ji, main aapki call hamari senior team se connect kar rahi hoon, kripya line par rahein.'"
            ),
        }

    async def _handle_end_call_request(
        self, call_classification: str, reason: str
    ) -> dict[str, Any]:
        """Mark call classification and gracefully terminate the Plivo call after closing audio plays."""
        allowed = {
            "order",
            "custom_request",
            "wholesale_lead",
            "complaint",
            "inquiry",
            "caller_ended",
            "ai_completed",
        }
        norm_class = call_classification if call_classification in allowed else "ai_completed"
        reason_clean = (reason or "Call ended by AI assistant")[:190]

        if self.call_session_id:
            async with AsyncSessionLocal() as db:
                sess = await db.get(CallSession, self.call_session_id)
                if sess:
                    sess.call_classification = norm_class
                    sess.ended_by_ai = True
                    sess.end_call_reason = reason_clean
                    await db.commit()

        await state_store.publish_event(
            "call_ending",
            {
                "call_session_id": self.call_session_id,
                "call_uuid": self.call_uuid,
                "classification": norm_class,
                "reason": reason_clean,
            },
        )

        if not self._end_call_requested and not self._closed:
            self._end_call_requested = True
            self._end_call_task = asyncio.create_task(
                self._execute_graceful_end_call(norm_class, reason_clean),
                name=f"plivo-end-{self.call_uuid}",
            )

        return {
            "ending": True,
            "call_classification": norm_class,
            "reason": reason_clean,
            "instruction": "Wait silently; the phone line will disconnect automatically once closing speech finishes playing.",
        }

    async def _execute_graceful_end_call(self, classification: str, reason: str) -> None:
        # Let Gemini's closing spoken turn finish generating + flush through Plivo pacer
        await asyncio.sleep(0.8)
        if not self._turn_complete_event.is_set():
            try:
                await asyncio.wait_for(self._turn_complete_event.wait(), timeout=4.5)
            except asyncio.TimeoutError:
                pass
        await self.pacer.flush_remainder()
        await self.pacer.send_checkpoint_and_wait("pre_end_call", timeout=4.0)
        await asyncio.sleep(0.35)

        if not self.is_diagnostic:
            await hangup_live_call(self.call_uuid)

        self._closed = True
        try:
            await self.ws.close(code=1000)
        except Exception:
            pass
        logger.info(
            "Graceful AI end_call completed call=%s class=%s reason=%s",
            self.call_uuid,
            classification,
            reason,
        )

    async def _execute_delayed_plivo_transfer(
        self, manager_phone: str, reason: str, urgency: str, summary: str
    ) -> None:
        # Wait briefly for Gemini to speak its 1-line handoff sentence and flush via checkpoint
        await asyncio.sleep(1.5)
        await self.pacer.send_checkpoint_and_wait("pre_transfer_handoff", timeout=2.5)
        result = await transfer_live_call(self.call_uuid, manager_phone)

        async with AsyncSessionLocal() as db:
            sess = await db.get(CallSession, self.call_session_id) if self.call_session_id else None
            if sess:
                sess.transfer_target = manager_phone
                if result.get("transferred"):
                    sess.status = "transferring"
                    sess.transfer_status = "transfer_initiated"
                else:
                    sess.transfer_status = "failed"
                await db.commit()

        if not result.get("transferred"):
            self._transfer_requested = False
            # Record failed transfer callback & notify owner immediately
            async with AsyncSessionLocal() as db:
                enq = CustomerEnquiry(
                    enquiry_code=f"SDZ-TR-{self.call_session_id or 0}-{int(time.time()) % 10000}",
                    call_session_id=self.call_session_id,
                    customer_name="Caller (Transfer Failed)",
                    phone_number=self.customer_phone or self.caller_number,
                    product_interested="SDZ Foods Senior Team Escalation",
                    requirement=f"{reason}. {summary}".strip(),
                    ai_summary=f"Live transfer to {manager_phone} failed: {result.get('error')}",
                    action_required="Urgent SDZ Foods customer callback required",
                    callback_requested=True,
                    follow_up_required=True,
                    status="callback_pending",
                )
                db.add(enq)
                await db.commit()
                await db.refresh(enq)
                cb = CallbackRequest(
                    enquiry_id=enq.id,
                    call_session_id=self.call_session_id,
                    customer_name="Caller",
                    phone_number=self.customer_phone or self.caller_number,
                    reason=reason,
                    priority=urgency if urgency in {"normal", "high", "urgent"} else "high",
                    assigned_manager_phone=manager_phone,
                    transfer_attempted=True,
                    transfer_result=f"failed: {result.get('error')}",
                    status="pending",
                )
                db.add(cb)
                await db.commit()
                await db.refresh(cb)
                await enqueue_and_dispatch_owner_notifications(db, enq, callback=cb)

            if self.gemini:
                await self.gemini.send_text_prompt(
                    "SYSTEM UPDATE: Live transfer to the manager failed technically. "
                    "Politely apologize to the customer, do NOT claim transfer succeeded, "
                    "confirm that a high-priority callback has been scheduled and they will receive a call back shortly."
                )

    async def _silence_watchdog(self) -> None:
        try:
            while not self._closed:
                await asyncio.sleep(3.0)
                if (
                    self.direction == "outbound"
                    and not self._warned_two_min
                    and not self._end_call_requested
                    and (time.monotonic() - self._call_started_monotonic) >= 105.0
                ):
                    self._warned_two_min = True
                    if self.gemini:
                        await self.gemini.send_text_prompt(
                            "2-MINUTE RULE REMINDER: Around 2 minutes have elapsed on this daily distributor call. "
                            "Unless the distributor is actively dictating a large multi-item order, politely confirm details and close the call cleanly."
                        )
                if self.pacer.is_speaking or self._transfer_requested:
                    continue
                silent_secs = self.vad.seconds_since_speech()
                now = time.monotonic()
                if silent_secs >= 45.0:
                    if self.gemini:
                        await self.gemini.send_text_prompt(
                            "Customer has been silent for a long time. Politely thank them for calling and say goodbye warmly."
                        )
                    await asyncio.sleep(3.5)
                    await self.ws.close(code=1000)
                    break
                if silent_secs >= 18.0 and (now - self._last_silence_prompt_at) > 18.0:
                    self._last_silence_prompt_at = now
                    if self.gemini:
                        await self.gemini.send_text_prompt(
                            "Customer has been quiet for 18 seconds. Gently ask once in warm Hindi/Hinglish "
                            "if they are still on the line and how SDZ Foods Products can help them."
                        )
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("Silence watchdog ended: %s", exc)

    async def _on_gemini_error(self, error: str) -> None:
        logger.error("Gemini session failed for call %s: %s", self.call_uuid, error)
        if self.call_session_id:
            async with AsyncSessionLocal() as db:
                sess = await db.get(CallSession, self.call_session_id)
                if sess:
                    sess.error_message = error
                    await db.commit()
        if not self._closed:
            try:
                await self.ws.close(code=1011)
            except Exception:
                pass

    async def run(self) -> None:
        await self.ws.accept()
        session, store, product_list_text = await self._ensure_call_session()

        if not self.settings.gemini_api_key:
            logger.error("GEMINI_API_KEY missing during stream start for %s", self.call_uuid)
            await finalize_call_session(
                self.call_session_id,
                final_status="failed",
                error_message="GEMINI_API_KEY is not configured.",
            )
            await self.ws.close(code=1011)
            return

        effective_phone = session.customer_phone or self.customer_phone or self.caller_number
        system_instruction = build_smart_dukaan_system_instruction(
            store,
            caller_number=effective_phone,
            direction=session.direction,
            customer_name=session.customer_name,
            outbound_purpose=session.outbound_purpose,
            outbound_context=session.outbound_context,
            outbound_opening_line=session.outbound_opening_line,
            distributor_city=getattr(session, "distributor_city", ""),
            product_list_text=product_list_text,
        )
        tool_ctx = ToolRuntimeContext(
            call_session_id=self.call_session_id,
            call_uuid=self.call_uuid,
            caller_number=effective_phone,
            direction=session.direction,
            transfer_handler=self._handle_transfer_request,
            end_call_handler=self._handle_end_call_request,
        )
        callbacks = GeminiLiveCallbacks(
            on_audio_24k=self._handle_gemini_audio,
            on_turn_complete=self._handle_gemini_turn_complete,
            on_interrupted=self._handle_gemini_interrupted,
            on_input_transcript=lambda txt: self._append_turn("caller", txt),
            on_output_transcript=lambda txt: self._append_turn("assistant", txt),
            on_tool_event=self._handle_tool_event,
            on_session_error=self._on_gemini_error,
            on_end_call_marker=self._handle_end_call_request,
            on_input_transcript_delta=lambda txt: self._publish_transcript_delta("caller", txt),
            on_output_transcript_delta=lambda txt: self._publish_transcript_delta("assistant", txt),
        )
        self.gemini = GeminiLiveSessionRunner(
            model_name=store.gemini_model if store else self.settings.gemini_live_model,
            voice_name=store.gemini_voice if store else self.settings.gemini_voice_name,
            system_instruction=system_instruction,
            tool_ctx=tool_ctx,
            callbacks=callbacks,
            is_outbound=(session.direction == "outbound"),
        )

        self.pacer.start()
        self.gemini.start()
        connected = await self.gemini.wait_connected(timeout=10.0)
        if not connected:
            await self._on_gemini_error("Timed out connecting to Gemini Live API")
            return

        if self.call_session_id and self.gemini.active_model:
            async with AsyncSessionLocal() as db:
                sess = await db.get(CallSession, self.call_session_id)
                if sess:
                    sess.gemini_model_used = self.gemini.active_model
                    await db.commit()

        self._silence_task = asyncio.create_task(
            self._silence_watchdog(), name=f"silence-{self.call_uuid}"
        )

        try:
            while True:
                raw_msg = await self.ws.receive_text()
                data = json.loads(raw_msg)
                event = data.get("event")

                if event == "start":
                    start_obj = data.get("start", {})
                    self.stream_id = start_obj.get("streamId") or start_obj.get("stream_id")
                    if self.stream_id:
                        self.pacer.set_stream_id(self.stream_id)
                    media_fmt = start_obj.get("mediaFormat") or {}
                    if media_fmt.get("encoding") or media_fmt.get("sampleRate"):
                        enc = media_fmt.get("encoding", "")
                        sr = media_fmt.get("sampleRate", 16000)
                        ct = f"{enc};rate={sr}" if enc else self.settings.plivo_stream_content_type
                        self.transcoder = AudioBridgeTranscoder(
                            ct, self.settings.plivo_l16_endianness
                        )
                        self.pacer.spec = self.transcoder.spec
                    if self.call_session_id and self.stream_id:
                        async with AsyncSessionLocal() as db:
                            sess = await db.get(CallSession, self.call_session_id)
                            if sess:
                                sess.stream_id = self.stream_id
                                await db.commit()

                elif event == "media":
                    media = data.get("media", {})
                    payload_b64 = media.get("payload")
                    if not payload_b64:
                        continue
                    raw_audio = base64.b64decode(payload_b64)
                    pcm16 = self.transcoder.plivo_to_gemini_pcm16(raw_audio)
                    if pcm16:
                        self.vad.observe(pcm16, ai_speaking=self.pacer.is_speaking)
                        await self.gemini.send_audio_pcm16(pcm16)

                elif event == "playedStream":
                    cp_name = data.get("name") or data.get("checkpoint", {}).get("name")
                    if cp_name:
                        self.pacer.notify_played_stream(str(cp_name))

                elif event == "dtmf":
                    digit = (data.get("dtmf") or {}).get("digit")
                    if digit == "0":
                        await self.gemini.send_text_prompt(
                            "The customer pressed 0 on their keypad requesting to speak with a human executive."
                        )

                elif event == "stop":
                    break

        except WebSocketDisconnect:
            logger.info("Plivo stream disconnected for call %s", self.call_uuid)
        except Exception as exc:
            logger.exception("Error in call bridge for %s: %s", self.call_uuid, exc)
        finally:
            self._closed = True
            if self._silence_task and not self._silence_task.done():
                self._silence_task.cancel()
            if self._end_call_task and not self._end_call_task.done():
                self._end_call_task.cancel()
            await self.pacer.stop()
            if self.gemini:
                await self.gemini.stop()
            if self.call_session_id:
                final_status = "transferred" if self._transfer_requested else None
                try:
                    await asyncio.shield(
                        finalize_call_session(self.call_session_id, final_status=final_status)
                    )
                except asyncio.CancelledError:
                    pass
