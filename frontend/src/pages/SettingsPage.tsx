import React, { useEffect, useState } from "react";
import { Save } from "lucide-react";
import { apiRequest } from "../api/client";
import type { StoreSettings } from "../types";

export const SettingsPage: React.FC = () => {
  const [settings, setSettings] = useState<StoreSettings | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [voices, setVoices] = useState<Array<{ name: string; style: string }>>([]);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<{
      settings: StoreSettings;
      supported_models: string[];
      supported_voices: Array<{ name: string; style: string }>;
    }>("/api/admin/settings")
      .then((res) => {
        setSettings(res.settings);
        setModels(res.supported_models);
        setVoices(res.supported_voices);
      })
      .catch(() => {});
  }, []);

  if (!settings) {
    return <div style={{ color: "var(--text-muted)" }}>Loading Shree DM Electric Company settings...</div>;
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSavedMsg(null);
    try {
      const res = await apiRequest<{ settings: StoreSettings }>("/api/admin/settings", {
        method: "PATCH",
        body: JSON.stringify(settings),
      });
      setSettings(res.settings);
      setSavedMsg("Settings saved. All new incoming calls will use these settings immediately.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={handleSave}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>AI Voice, Business & Notification Settings</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Configure Shree DM Electric Company shop details, Gemini Live voice persona, human transfer routing, and owner alerts
          </p>
        </div>
        <button className="btn btn-primary" type="submit" disabled={saving}>
          <Save size={15} /> {saving ? "Saving..." : "Save Settings"}
        </button>
      </div>

      {savedMsg && (
        <div className="badge badge-success" style={{ marginBottom: 16, padding: "10px 14px", borderRadius: 8 }}>
          {savedMsg}
        </div>
      )}

      <div className="split-grid" style={{ alignItems: "start" }}>
        <div className="card card-pad" style={{ display: "grid", gap: 14 }}>
          <h3 style={{ margin: 0, fontSize: 16 }}>Business & Store Information</h3>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Store Name</label>
            <input
              className="input"
              value={settings.store_name}
              onChange={(e) => setSettings({ ...settings, store_name: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Store Address</label>
            <textarea
              className="textarea"
              rows={2}
              value={settings.address}
              onChange={(e) => setSettings({ ...settings, address: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Opening Hours</label>
            <input
              className="input"
              value={settings.opening_hours}
              onChange={(e) => setSettings({ ...settings, opening_hours: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Support Email</label>
            <input
              className="input"
              value={settings.support_email}
              onChange={(e) => setSettings({ ...settings, support_email: e.target.value })}
            />
          </div>
          <div className="split-grid">
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600 }}>Shop Contact Number</label>
              <input
                className="input"
                value={settings.contact_number}
                placeholder="+9198XXXXXXXX"
                onChange={(e) => setSettings({ ...settings, contact_number: e.target.value })}
              />
            </div>
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600 }}>Official Shop WhatsApp Number</label>
              <input
                className="input"
                value={settings.official_whatsapp_number}
                placeholder="+9198XXXXXXXX"
                onChange={(e) =>
                  setSettings({ ...settings, official_whatsapp_number: e.target.value })
                }
              />
            </div>
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Brands Dealt In</label>
            <textarea
              className="textarea"
              rows={2}
              placeholder="Philips, Havells, Polycab, Crompton, Schneider Electric, Finolex, Anchor..."
              value={settings.brands_dealt_in}
              onChange={(e) => setSettings({ ...settings, brands_dealt_in: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Delivery Availability</label>
            <textarea
              className="textarea"
              rows={2}
              value={settings.delivery_availability}
              onChange={(e) =>
                setSettings({ ...settings, delivery_availability: e.target.value })
              }
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Payment Options</label>
            <input
              className="input"
              value={settings.payment_options}
              onChange={(e) => setSettings({ ...settings, payment_options: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>General Business Information</label>
            <textarea
              className="textarea"
              rows={2}
              value={settings.business_info}
              onChange={(e) => setSettings({ ...settings, business_info: e.target.value })}
            />
          </div>

          <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "4px 0" }} />
          <h3 style={{ margin: 0, fontSize: 16 }}>Quotation Team Transfer & Owner Alerts</h3>

          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Quotation Executive / Manager Name</label>
            <input
              className="input"
              value={settings.manager_name}
              onChange={(e) => setSettings({ ...settings, manager_name: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Manager Phone Number (E.164 e.g. +9198...)</label>
            <input
              className="input"
              value={settings.manager_phone}
              placeholder="+9198XXXXXXXX"
              onChange={(e) => setSettings({ ...settings, manager_phone: e.target.value })}
            />
          </div>
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13.5, fontWeight: 600 }}>
            <input
              type="checkbox"
              checked={settings.manager_available}
              onChange={(e) => setSettings({ ...settings, manager_available: e.target.checked })}
            />
            Manager currently available for live call transfers
          </label>

          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Owner Notification Phone (WhatsApp & SMS)</label>
            <input
              className="input"
              value={settings.owner_phone}
              placeholder="+9198XXXXXXXX"
              onChange={(e) => setSettings({ ...settings, owner_phone: e.target.value })}
            />
          </div>
          <div style={{ display: "flex", gap: 18 }}>
            <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 13.5 }}>
              <input
                type="checkbox"
                checked={settings.whatsapp_enabled}
                onChange={(e) => setSettings({ ...settings, whatsapp_enabled: e.target.checked })}
              />
              Enable WhatsApp Alerts
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 13.5 }}>
              <input
                type="checkbox"
                checked={settings.sms_enabled}
                onChange={(e) => setSettings({ ...settings, sms_enabled: e.target.checked })}
              />
              Enable India DLT SMS Alerts
            </label>
          </div>
        </div>

        <div className="card card-pad" style={{ display: "grid", gap: 14 }}>
          <h3 style={{ margin: 0, fontSize: 16 }}>Gemini Live Voice & Greeting</h3>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Gemini Live Model</label>
            <select
              className="select"
              value={settings.gemini_model}
              onChange={(e) => setSettings({ ...settings, gemini_model: e.target.value })}
            >
              {models.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>AI Voice Persona</label>
            <select
              className="select"
              value={settings.gemini_voice}
              onChange={(e) => setSettings({ ...settings, gemini_voice: e.target.value })}
            >
              {voices.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.name} — {v.style}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>
              Opening Greeting (supports <code>[SHOP NAME]</code> placeholder)
            </label>
            <textarea
              className="textarea"
              rows={3}
              value={settings.greeting_text}
              onChange={(e) => setSettings({ ...settings, greeting_text: e.target.value })}
            />
          </div>

          <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13.5, fontWeight: 600 }}>
            <input
              type="checkbox"
              checked={settings.recording_notice_enabled}
              onChange={(e) =>
                setSettings({ ...settings, recording_notice_enabled: e.target.checked })
              }
            />
            Announce call recording & transcription notice
          </label>

          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Recording Notice Text</label>
            <input
              className="input"
              value={settings.recording_notice_text}
              onChange={(e) =>
                setSettings({ ...settings, recording_notice_text: e.target.value })
              }
            />
          </div>

          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Additional Custom Shop Instructions</label>
            <textarea
              className="textarea"
              rows={3}
              placeholder="e.g. Mention GST billing for contractors and bulk project orders..."
              value={settings.system_prompt_extra}
              onChange={(e) => setSettings({ ...settings, system_prompt_extra: e.target.value })}
            />
          </div>
        </div>
      </div>
    </form>
  );
};
