import os

from fastapi.testclient import TestClient
import plivo.utils

from app.core.config import get_settings
from app.db.base import AsyncSessionLocal
from app.db.models import StoreSetting
from app.main import app


def _plivo_v3_headers(method: str, url: str, auth_token: str, params: dict | None = None) -> dict[str, str]:
    nonce = "test-nonce-123456"
    from plivo.utils.signature_v3 import construct_get_url, construct_post_url, get_signature_v3

    p = params or {}
    base_url = (
        construct_get_url(url, p).decode("utf-8")
        if method.upper() == "GET"
        else construct_post_url(url, p).decode("utf-8")
    )
    sig = get_signature_v3(auth_token.encode("utf-8"), base_url, nonce.encode("utf-8")).decode("utf-8")
    return {
        "X-Plivo-Signature-V3": sig,
        "X-Plivo-Signature-V3-Nonce": nonce,
    }


def test_plivo_signature_verification_and_idempotency(monkeypatch) -> None:
    monkeypatch.setenv("PLIVO_AUTH_TOKEN", "test_plivo_token_secret")
    monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "false")
    get_settings.cache_clear()

    with TestClient(app) as client:
        import asyncio

        async def _set_mode(mode: str) -> None:
            async with AsyncSessionLocal() as db:
                st = await db.get(StoreSetting, 1)
                if st:
                    st.voice_engine_mode = mode
                    await db.commit()

        asyncio.run(_set_mode("gemini_live"))

        # 1. Unsigned webhook must be rejected with 403
        unauth = client.post("/api/plivo/answer", data={"CallUUID": "call-unauth-1"})
        assert unauth.status_code == 403

        # 2. Properly signed V3 webhook succeeds and returns <Stream> XML
        form = {
            "CallUUID": "call-signed-101",
            "From": "+919811122233",
            "To": "+912240011223",
        }
        headers = _plivo_v3_headers(
            "POST", "http://testserver/api/plivo/answer", "test_plivo_token_secret", form
        )
        ok = client.post("/api/plivo/answer", data=form, headers=headers)
        assert ok.status_code == 200
        assert "text/xml" in ok.headers["content-type"] or "application/xml" in ok.headers["content-type"]
        assert "<Stream" in ok.text
        assert 'bidirectional="true"' in ok.text
        assert 'keepCallAlive="true"' in ok.text
        assert "SDZ Foods Products" in ok.text

        # 3. Duplicate webhook delivery is idempotent
        ok_dup = client.post("/api/plivo/answer", data=form, headers=headers)
        assert ok_dup.status_code == 200

        # 4. Transfer Dial action fallback when manager does not answer
        dial_form = {
            "CallUUID": "call-signed-101",
            "From": "+919811122233",
            "DialStatus": "no-answer",
            "DialHangupCause": "NO_ANSWER",
        }
        dial_headers = _plivo_v3_headers(
            "POST",
            "http://testserver/api/plivo/dial-action?call_uuid=call-signed-101",
            "test_plivo_token_secret",
            dial_form,
        )
        dial_resp = client.post(
            "/api/plivo/dial-action?call_uuid=call-signed-101",
            data=dial_form,
            headers=dial_headers,
        )
        assert dial_resp.status_code == 200
        assert "<Speak" in dial_resp.text
        assert "callback" in dial_resp.text.lower()

        # 5. Missing GEMINI_API_KEY serves safe spoken fallback instead of silent stream
        monkeypatch.setenv("GEMINI_API_KEY", "")
        get_settings.cache_clear()
        form_fb = {
            "CallUUID": "call-signed-fallback-102",
            "From": "+919811122233",
            "To": "+912240011223",
        }
        headers_fb = _plivo_v3_headers(
            "POST", "http://testserver/api/plivo/answer", "test_plivo_token_secret", form_fb
        )
        fb_resp = client.post("/api/plivo/answer", data=form_fb, headers=headers_fb)
        assert fb_resp.status_code == 200
        assert "<Speak" in fb_resp.text
        assert "<Stream" not in fb_resp.text
        assert "SDZ Foods Products" in fb_resp.text

        # 6. Outbound webhooks: /outbound-answer & /ring & missed /hangup
        monkeypatch.setenv("GEMINI_API_KEY", "test_gemini_key")
        get_settings.cache_clear()
        out_form = {
            "CallUUID": "call-outbound-201",
            "RequestUUID": "req-outbound-201",
            "From": "+912240011223",
            "To": "+919811199988",
        }
        out_headers = _plivo_v3_headers(
            "POST",
            "http://testserver/api/plivo/outbound-answer",
            "test_plivo_token_secret",
            out_form,
        )
        out_resp = client.post("/api/plivo/outbound-answer", data=out_form, headers=out_headers)
        assert out_resp.status_code == 200
        assert "<Stream" in out_resp.text
        assert "direction=outbound" in out_resp.text

        # Unsigned outbound-answer rejected
        unauth_out = client.post("/api/plivo/outbound-answer", data=out_form)
        assert unauth_out.status_code == 403

        # Missed outbound hangup updates session cleanly
        hangup_form = {
            "CallUUID": "call-outbound-missed-202",
            "RequestUUID": "req-outbound-missed-202",
            "CallStatus": "no-answer",
            "HangupCause": "NO_ANSWER",
        }
        # First fire /outbound-answer or /ring for 202 so session exists, then hangup
        ring_form = {
            "CallUUID": "call-outbound-missed-202",
            "RequestUUID": "req-outbound-missed-202",
            "CallStatus": "ringing",
        }
        assert client.post("/api/plivo/outbound-answer", data={
            "CallUUID": "call-outbound-missed-202",
            "From": "+912240011223",
            "To": "+919811100022",
        }, headers=_plivo_v3_headers(
            "POST", "http://testserver/api/plivo/outbound-answer", "test_plivo_token_secret", {
                "CallUUID": "call-outbound-missed-202",
                "From": "+912240011223",
                "To": "+919811100022",
            }
        )).status_code == 200
        assert client.post(
            "/api/plivo/ring",
            data=ring_form,
            headers=_plivo_v3_headers(
                "POST", "http://testserver/api/plivo/ring", "test_plivo_token_secret", ring_form
            ),
        ).status_code == 200
        assert client.post(
            "/api/plivo/hangup",
            data=hangup_form,
            headers=_plivo_v3_headers(
                "POST", "http://testserver/api/plivo/hangup", "test_plivo_token_secret", hangup_form
            ),
        ).status_code == 200
        asyncio.run(_set_mode("free_demo"))

    get_settings.cache_clear()
