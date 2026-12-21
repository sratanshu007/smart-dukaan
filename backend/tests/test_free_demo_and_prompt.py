import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.db.base import AsyncSessionLocal, init_db
from app.db.seed import ensure_seed_data
from app.main import app


@pytest.mark.asyncio
async def test_dynamic_prompt_and_free_demo_call_flow():
    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)
        from app.db.models import StoreSetting
        st = await db.get(StoreSetting, 1)
        if st:
            st.voice_engine_mode = "free_demo"
            await db.commit()

    settings = get_settings()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. Login
        login = await client.post(
            "/api/auth/login",
            json={
                "username": settings.admin_username,
                "password": settings.admin_password,
            },
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # 2. Update company name, agent name & custom prompt from dashboard
        custom_prompt = (
            "## Role\nआप \"{{agent_name}}\" हैं, {{company_name}} की कस्टमर केयर एग्जीक्यूटिव।\n"
            "शहर: {{distributor_city}}, डिस्ट्रीब्यूटर: {{distributor_name}}\n"
            "प्रोडक्ट लिस्ट:\n{{product_list}}"
        )
        patch = await client.patch(
            "/api/admin/settings",
            headers=headers,
            json={
                "store_name": "Bharat Bakery Foods",
                "agent_name": "प्रिया",
                "custom_system_prompt": custom_prompt,
                "custom_catalogue_text": "प्रोडक्ट लिस्ट:\n1. Special Paneer Rusk 300gm – 1 CB = 20 pkt – ₹850\nनियम: Milk Rusk 300gm और 275gm दोनों पूछें।",
                "voice_engine_mode": "free_demo",
                "free_llm_provider": "demo_builtin",
            },
        )
        assert patch.status_code == 200
        assert patch.json()["settings"]["store_name"] == "Bharat Bakery Foods"

        # 3. Preview rendered prompt reflects dashboard changes + live custom_catalogue_text immediately
        prev = await client.get(
            "/api/admin/prompt-preview?distributor_name=Verma%20Traders&distributor_city=Lucknow",
            headers=headers,
        )
        assert prev.status_code == 200
        rendered = prev.json()["rendered_prompt"]
        assert "Bharat Bakery Foods" in rendered
        assert "Verma Traders" in rendered
        assert "Lucknow" in rendered
        assert "Special Paneer Rusk 300gm" in rendered
        assert "₹850" in rendered

        # 4. Start Free Demo Call (₹0 zero-key mode)
        start = await client.post(
            "/api/admin/demo/call/start",
            headers=headers,
            json={
                "distributor_name": "Verma Traders",
                "distributor_city": "Lucknow",
                "phone_number": "+919876543210",
                "direction": "outbound",
            },
        )
        assert start.status_code == 200
        call_id = start.json()["call_session_id"]
        assert "Bharat Bakery Foods" in start.json()["opening_line"]

        # 5. Ask for Milk Rusk without size -> must ask 300gm vs 275gm
        t1 = await client.post(
            f"/api/admin/demo/call/{call_id}/turn",
            headers=headers,
            json={"user_text": "Milk Rusk 10 carton chahiye"},
        )
        assert t1.status_code == 200
        assert "300gm" in t1.json()["reply_text"] and "275gm" in t1.json()["reply_text"]

        # 6. Specify size + qty + delivery
        t2 = await client.post(
            f"/api/admin/demo/call/{call_id}/turn",
            headers=headers,
            json={"user_text": "Milk Rusk 300gm 10 CB kal tak"},
        )
        assert t2.status_code == 200
        assert t2.json()["report_json"]["order_received"] is True
        assert len(t2.json()["report_json"]["order_items"]) == 1

        # 7. Confirm order -> triggers clean closing & JSON report
        t3 = await client.post(
            f"/api/admin/demo/call/{call_id}/turn",
            headers=headers,
            json={"user_text": "Haan sahi hai confirm kar do"},
        )
        assert t3.status_code == 200
        assert t3.json()["should_end_call"] is True

        # 8. End & save report
        end = await client.post(
            f"/api/admin/demo/call/{call_id}/end",
            headers=headers,
            json={"reason": "ai_completed"},
        )
        assert end.status_code == 200
        final_report = end.json()["report_json"]
        assert final_report["distributor_name"] == "Verma Traders"
        assert final_report["city"] == "Lucknow"
        assert final_report["order_received"] is True
        assert end.json()["saved_enquiry_code"] is not None

        # Restore default SDZ Foods name, prompt & catalogue after test
        default_prompt = prev.json()["default_template"]
        from app.voice.prompts import DEFAULT_DISTRIBUTOR_PRODUCT_LIST
        await client.patch(
            "/api/admin/settings",
            headers=headers,
            json={
                "store_name": "SDZ Foods Products",
                "custom_system_prompt": default_prompt,
                "custom_catalogue_text": DEFAULT_DISTRIBUTOR_PRODUCT_LIST,
                "free_llm_provider": "auto",
            },
        )


@pytest.mark.asyncio
async def test_live_plivo_free_voice_webhooks_e2e(monkeypatch):
    """Verify real Plivo /outbound-answer -> /free-input flow runs with zero Gemini key."""
    monkeypatch.setenv("ALLOW_UNSIGNED_DEV_WEBHOOKS", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.onrender.com")
    get_settings.cache_clear()

    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)
        from app.db.models import StoreSetting
        st = await db.get(StoreSetting, 1)
        if st:
            st.voice_engine_mode = "free_demo"
            await db.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Outbound call answered in free mode returns <GetInput inputType="speech dtmf">
        ans = await client.post(
            "/api/plivo/outbound-answer",
            data={
                "CallUUID": "plivo-free-live-001",
                "From": "+912240011223",
                "To": "+919876543210",
            },
        )
        assert ans.status_code == 200
        assert "<GetInput" in ans.text
        assert "/api/plivo/free-input?call_session_id=" in ans.text

        # Extract call_session_id from action URL
        import re
        m = re.search(r"call_session_id=(\d+)", ans.text)
        assert m is not None
        sid = m.group(1)

        # Turn 1: Milk Rusk without size
        t1 = await client.post(
            f"/api/plivo/free-input?call_session_id={sid}",
            data={"Speech": "Milk Rusk 5 carton chahiye"},
        )
        assert t1.status_code == 200
        assert "300gm" in t1.text and "275gm" in t1.text

        # Turn 2: Confirm order with size
        t2 = await client.post(
            f"/api/plivo/free-input?call_session_id={sid}",
            data={"Speech": "Milk Rusk 300gm 5 CB kal tak"},
        )
        assert t2.status_code == 200
        assert "<GetInput" in t2.text

        # Turn 3: Confirm -> Hangup XML
        t3 = await client.post(
            f"/api/plivo/free-input?call_session_id={sid}",
            data={"Speech": "Haan sahi hai confirm kar do"},
        )
        assert t3.status_code == 200
        assert "<Hangup" in t3.text

        # Retry fallback check: 2nd /answer hit on same CallUUID auto-switches to <Record>
        ans_1 = await client.post(
            "/api/plivo/answer",
            data={"CallUUID": "plivo-retry-test-999", "From": "+919876543210", "To": "+918065585429"},
        )
        assert ans_1.status_code == 200
        assert "text/xml" in ans_1.headers.get("content-type", "")
        assert '<?xml version="1.0" encoding="UTF-8"?>' in ans_1.text
        assert "<GetInput" in ans_1.text
        assert 'speechEndTimeout="3"' in ans_1.text

        ans_2 = await client.post(
            "/api/plivo/answer",
            data={"CallUUID": "plivo-retry-test-999", "From": "+919876543210", "To": "+918065585429"},
        )
        assert ans_2.status_code == 200
        assert "<Record" in ans_2.text
        assert "/api/plivo/free-record?call_session_id=" in ans_2.text

        import app.api.plivo as plivo_mod
        plivo_mod._PREFER_RECORD_FALLBACK = False

        # Test /api/plivo/free-record with mocked Groq Whisper + Plivo Recording MP3
        from unittest.mock import AsyncMock, MagicMock, patch

        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_mock_key")
        get_settings.cache_clear()

        mock_rec_resp = MagicMock()
        mock_rec_resp.content = b"ID3" + b"\x00" * 4000
        mock_rec_resp.raise_for_status = MagicMock()

        mock_whisper_resp = MagicMock()
        mock_whisper_resp.status_code = 200
        mock_whisper_resp.raise_for_status = MagicMock()
        mock_whisper_resp.json = MagicMock(
            return_value={
                "text": "Milk Rusk 300gm ke 5 CB kal subah ke liye likh lo",
                "segments": [{"no_speech_prob": 0.05}],
            }
        )

        mock_chat_resp = MagicMock()
        mock_chat_resp.status_code = 200
        mock_chat_resp.raise_for_status = MagicMock()
        mock_chat_resp.json = MagicMock(
            return_value={
                "choices": [
                    {
                        "message": {
                            "content": '{"reply": "जी नोट कर लिया, Milk Rusk 300gm के 5 CB कल सुबह के लिए। और कुछ जोड़ना है?", "should_end_call": false, "report_update": {"order_received": true, "order_items": [{"product": "Milk Rusk 300gm", "quantity": "5", "unit": "CB", "delivery_by": "कल सुबह", "notes": ""}], "summary": "Milk Rusk 300gm 5 CB order"}}'
                        }
                    }
                ]
            }
        )

        mock_http = MagicMock()
        mock_http.get = AsyncMock(return_value=mock_rec_resp)

        async def _post_side_effect(url, **kwargs):
            if "transcriptions" in str(url):
                return mock_whisper_resp
            return mock_chat_resp

        mock_http.post = AsyncMock(side_effect=_post_side_effect)

        with patch("app.api.plivo.get_shared_http_client", return_value=mock_http), patch(
            "app.voice.free_brain.get_shared_http_client", return_value=mock_http
        ):
            rec_ans = await client.post(
                "/api/plivo/answer",
                data={"CallUUID": "plivo-record-order-101", "From": "+919876543210", "To": "+918065585429"},
            )
            assert rec_ans.status_code == 200
            m_rec = re.search(r"call_session_id=(\d+)", rec_ans.text)
            assert m_rec is not None
            rec_sid = int(m_rec.group(1))

            rec_turn = await client.post(
                f"/api/plivo/free-record?call_session_id={rec_sid}",
                data={
                    "RecordUrl": "https://aps1.media.plivo.com/v1/Account/TEST/Recording/rec123.mp3",
                    "RecordingDuration": "4",
                },
            )
            assert rec_turn.status_code == 200
            assert "Milk Rusk 300gm" in rec_turn.text

            async with AsyncSessionLocal() as db:
                from app.db.models import CallSession
                saved_sess = await db.get(CallSession, rec_sid)
                assert saved_sess is not None
                assert (saved_sess.gemini_model_used or "").startswith("free:groq")
                assert saved_sess.report_json is not None
                assert saved_sess.report_json["order_received"] is True
                assert saved_sess.report_json["order_items"][0]["product"] == "Milk Rusk 300gm"

            # Silence reprompt -> 2nd consecutive silence hangs up cleanly
            sil_1 = await client.post(
                f"/api/plivo/free-record?call_session_id={rec_sid}",
                data={"RecordingDuration": "0"},
            )
            assert sil_1.status_code == 200
            assert "<Record" in sil_1.text

            sil_2 = await client.post(
                f"/api/plivo/free-record?call_session_id={rec_sid}",
                data={"RecordingDuration": "0"},
            )
            assert sil_2.status_code == 200
            assert "<Hangup" in sil_2.text

        plivo_mod._PREFER_RECORD_FALLBACK = False
        async with AsyncSessionLocal() as db:
            from app.db.models import StoreSetting
            st = await db.get(StoreSetting, 1)
            if st:
                st.voice_engine_mode = "gemini_live"
                await db.commit()
        get_settings.cache_clear()

