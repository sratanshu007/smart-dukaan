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
                "voice_engine_mode": "free_demo",
                "free_llm_provider": "demo_builtin",
            },
        )
        assert patch.status_code == 200
        assert patch.json()["settings"]["store_name"] == "Bharat Bakery Foods"

        # 3. Preview rendered prompt reflects dashboard changes + live catalogue immediately
        prev = await client.get(
            "/api/admin/prompt-preview?distributor_name=Verma%20Traders&distributor_city=Lucknow",
            headers=headers,
        )
        assert prev.status_code == 200
        rendered = prev.json()["rendered_prompt"]
        assert "Bharat Bakery Foods" in rendered
        assert "Verma Traders" in rendered
        assert "Lucknow" in rendered
        assert "Milk Rusk 300gm" in rendered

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

        # Restore default SDZ Foods name & default prompt after test
        default_prompt = prev.json()["default_template"]
        await client.patch(
            "/api/admin/settings",
            headers=headers,
            json={
                "store_name": "SDZ Foods Products",
                "custom_system_prompt": default_prompt,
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

