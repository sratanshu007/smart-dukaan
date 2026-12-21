import React, { useEffect, useState } from "react";
import { Eye, RotateCcw, Save, Sparkles, X } from "lucide-react";
import { apiRequest } from "../api/client";
import type { StoreSettings } from "../types";

const PLACEHOLDERS = [
  "{{company_name}}",
  "{{agent_name}}",
  "{{distributor_name}}",
  "{{distributor_city}}",
  "{{today_date}}",
  "{{product_list}}",
];

export const SettingsPage: React.FC = () => {
  const [settings, setSettings] = useState<StoreSettings | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [voices, setVoices] = useState<Array<{ name: string; style: string }>>([]);
  const [freeProviders, setFreeProviders] = useState<Array<{ id: string; label: string }>>([]);
  const [freeTtsVoices, setFreeTtsVoices] = useState<Array<{ name: string; label: string }>>([]);
  const [defaultPrompt, setDefaultPrompt] = useState<string>("");
  const [previewText, setPreviewText] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<{
      settings: StoreSettings;
      supported_models: string[];
      supported_voices: Array<{ name: string; style: string }>;
      supported_free_llm_providers?: Array<{ id: string; label: string }>;
      supported_free_tts_voices?: Array<{ name: string; label: string }>;
      default_master_prompt?: string;
    }>("/api/admin/settings")
      .then((res) => {
        setSettings(res.settings);
        setModels(res.supported_models);
        setVoices(res.supported_voices);
        setFreeProviders(res.supported_free_llm_providers || []);
        setFreeTtsVoices(res.supported_free_tts_voices || []);
        setDefaultPrompt(res.default_master_prompt || "");
      })
      .catch(() => {});
  }, []);

  if (!settings) {
    return <div style={{ color: "var(--text-muted)" }}>Loading settings...</div>;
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
      setSavedMsg("Settings saved! All Free Demo Calls and Live Calls will immediately use your updated Company Name, Prompt, and Catalogue.");
    } finally {
      setSaving(false);
    }
  };

  const openPromptPreview = async () => {
    try {
      // Save nothing — preview current DB state
      const res = await apiRequest<{ rendered_prompt: string }>(
        "/api/admin/prompt-preview?distributor_name=Sharma%20Traders&distributor_city=Kanpur"
      );
      setPreviewText(res.rendered_prompt);
    } catch {
      setPreviewText("Could not load preview.");
    }
  };

  const insertPlaceholder = (token: string) => {
    setSettings((prev) =>
      prev
        ? {
            ...prev,
            custom_system_prompt: `${prev.custom_system_prompt || ""}${
              (prev.custom_system_prompt || "").endsWith(" ") || !(prev.custom_system_prompt || "") ? "" : " "
            }${token}`,
          }
        : prev
    );
  };

  return (
    <form onSubmit={handleSave}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>AI Customer Care, Company & Order Settings</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Configure SDZ Foods Products profile, Hindi/Hinglish voice executive, sales/support escalation, and owner alerts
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

      {/* Full-Width Free Demo Voice Engine & Editable Master Prompt */}
      <div className="card card-pad" style={{ marginBottom: 16, display: "grid", gap: 14, border: "1px solid #99f6e4", background: "#f0fdfa" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 16, display: "flex", alignItems: "center", gap: 7, color: "#0f766e" }}>
              <Sparkles size={17} /> 100% Free Demo Stack (Brain · STT · TTS)
            </h3>
            <p style={{ margin: "3px 0 0", fontSize: 12.5, color: "#115e59" }}>
              Use ₹0 free options for live browser demos — zero paid API keys required!
            </p>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn btn-sm" onClick={openPromptPreview}>
              <Eye size={14} /> Preview Rendered Prompt
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setSettings({ ...settings, custom_system_prompt: defaultPrompt })}
            >
              <RotateCcw size={14} /> Reset to Default Priya Prompt
            </button>
          </div>
        </div>

        <div className="split-grid">
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Voice Engine Mode</label>
            <select
              className="select"
              value={settings.voice_engine_mode || "free_demo"}
              onChange={(e) => setSettings({ ...settings, voice_engine_mode: e.target.value })}
            >
              <option value="free_demo">₹0 Free Demo Mode (Free Brain + Edge/Browser TTS + Web STT)</option>
              <option value="gemini_live">Plivo + Gemini Live Native Audio (Paid API)</option>
            </select>
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Free Brain (LLM) Provider</label>
            <select
              className="select"
              value={settings.free_llm_provider || "auto"}
              onChange={(e) => setSettings({ ...settings, free_llm_provider: e.target.value })}
            >
              {(freeProviders.length
                ? freeProviders
                : [{ id: "auto", label: "Auto Free Chain (Groq → Ollama → Gemini → Built-in)" }]
              ).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="split-grid">
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Agent Name (used in <code>{"{{agent_name}}"}</code>)</label>
            <input
              className="input"
              value={settings.agent_name || "प्रिया"}
              onChange={(e) => setSettings({ ...settings, agent_name: e.target.value })}
              placeholder="प्रिया"
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Free STT Language (Browser Web Speech API)</label>
            <select
              className="select"
              value={settings.free_stt_language || "hi-IN"}
              onChange={(e) => setSettings({ ...settings, free_stt_language: e.target.value })}
            >
              <option value="hi-IN">Hindi / Hinglish (hi-IN)</option>
              <option value="en-IN">Indian English (en-IN)</option>
            </select>
          </div>
        </div>

        <div className="split-grid">
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Free TTS Provider</label>
            <select
              className="select"
              value={settings.free_tts_provider || "edge_tts"}
              onChange={(e) => setSettings({ ...settings, free_tts_provider: e.target.value })}
            >
              <option value="edge_tts">Edge Neural TTS (Free Hindi Voice — Best)</option>
              <option value="browser_tts">Browser Built-in speechSynthesis (100% Offline Free)</option>
            </select>
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Free Neural TTS Voice</label>
            <select
              className="select"
              value={settings.free_tts_voice || "hi-IN-SwaraNeural"}
              onChange={(e) => setSettings({ ...settings, free_tts_voice: e.target.value })}
            >
              {(freeTtsVoices.length
                ? freeTtsVoices
                : [{ name: "hi-IN-SwaraNeural", label: "Swara (Hindi Female — Recommended)" }]
              ).map((v) => (
                <option key={v.name} value={v.name}>
                  {v.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="split-grid">
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Groq Free API Key (optional — super fast Hindi LLM)</label>
            <input
              className="input"
              type="password"
              placeholder="gsk_... (optional, free at console.groq.com)"
              value={settings.groq_api_key || ""}
              onChange={(e) => setSettings({ ...settings, groq_api_key: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Ollama Local URL &amp; Model (optional — local free LLM)</label>
            <div style={{ display: "flex", gap: 6 }}>
              <input
                className="input"
                value={settings.ollama_base_url || "http://localhost:11434"}
                onChange={(e) => setSettings({ ...settings, ollama_base_url: e.target.value })}
                placeholder="http://localhost:11434"
              />
              <input
                className="input"
                style={{ maxWidth: 150 }}
                value={settings.ollama_model || "qwen2.5:3b"}
                onChange={(e) => setSettings({ ...settings, ollama_model: e.target.value })}
                placeholder="qwen2.5:3b"
              />
            </div>
          </div>
        </div>

        <div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6, marginBottom: 6 }}>
            <label style={{ fontSize: 13, fontWeight: 700, color: "#0f172a" }}>
              Editable Master Calling Prompt (Effective Immediately in Free Demo &amp; Live Calls!)
            </label>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
              {PLACEHOLDERS.map((tok) => (
                <button
                  key={tok}
                  type="button"
                  className="btn btn-sm"
                  style={{ fontSize: 11, padding: "2px 7px", fontFamily: "monospace" }}
                  onClick={() => insertPlaceholder(tok)}
                >
                  +{tok}
                </button>
              ))}
            </div>
          </div>
          <textarea
            className="textarea"
            rows={16}
            style={{ fontFamily: "monospace", fontSize: 12.5, lineHeight: 1.5, background: "#ffffff" }}
            value={settings.custom_system_prompt ?? defaultPrompt}
            onChange={(e) => setSettings({ ...settings, custom_system_prompt: e.target.value })}
          />
          <div style={{ fontSize: 11.5, color: "#475569", marginTop: 4 }}>
            Note: <code>{"{{company_name}}"}</code> comes from Company Name below, and <code>{"{{product_list}}"}</code> is automatically pulled live from your <strong>CB Rate List (Products)</strong> tab!
          </div>
        </div>
      </div>

      {previewText && (
        <div className="modal-backdrop">
          <div className="modal-card card-pad" style={{ maxWidth: 820 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
              <h3 style={{ margin: 0 }}>Live Rendered Prompt Preview (Saved DB Values)</h3>
              <button type="button" className="btn btn-sm" onClick={() => setPreviewText(null)}>
                <X size={15} />
              </button>
            </div>
            <pre
              style={{
                margin: 0,
                maxHeight: "65vh",
                overflowY: "auto",
                whiteSpace: "pre-wrap",
                fontSize: 12,
                fontFamily: "monospace",
                background: "#0f172a",
                color: "#e2e8f0",
                padding: 14,
                borderRadius: 10,
              }}
            >
              {previewText}
            </pre>
          </div>
        </div>
      )}

      <div className="split-grid" style={{ alignItems: "start" }}>
        <div className="card card-pad" style={{ display: "grid", gap: 14 }}>
          <h3 style={{ margin: 0, fontSize: 16 }}>Company Information</h3>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Company Name</label>
            <input
              className="input"
              value={settings.store_name}
              onChange={(e) => setSettings({ ...settings, store_name: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Service Coverage / Office Address</label>
            <textarea
              className="textarea"
              rows={2}
              value={settings.address}
              onChange={(e) => setSettings({ ...settings, address: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Business Hours</label>
            <input
              className="input"
              value={settings.opening_hours}
              onChange={(e) => setSettings({ ...settings, opening_hours: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Support / Inquiry Email</label>
            <input
              className="input"
              value={settings.support_email}
              onChange={(e) => setSettings({ ...settings, support_email: e.target.value })}
            />
          </div>
          <div className="split-grid">
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600 }}>Business Contact Number</label>
              <input
                className="input"
                value={settings.contact_number}
                placeholder="+9198XXXXXXXX"
                onChange={(e) => setSettings({ ...settings, contact_number: e.target.value })}
              />
            </div>
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600 }}>Official WhatsApp Number</label>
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
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Product Lines / Categories</label>
            <textarea
              className="textarea"
              rows={2}
              value={settings.brands_dealt_in}
              onChange={(e) => setSettings({ ...settings, brands_dealt_in: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Delivery Policy & Locations</label>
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
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Order Confirmation & Payment Policy</label>
            <input
              className="input"
              value={settings.payment_options}
              onChange={(e) => setSettings({ ...settings, payment_options: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>About SDZ Foods Products</label>
            <textarea
              className="textarea"
              rows={2}
              value={settings.business_info}
              onChange={(e) => setSettings({ ...settings, business_info: e.target.value })}
            />
          </div>

          <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "4px 0" }} />
          <h3 style={{ margin: 0, fontSize: 16 }}>Sales Team Escalation & Owner Notifications</h3>

          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Sales / Support Manager Name</label>
            <input
              className="input"
              value={settings.manager_name}
              onChange={(e) => setSettings({ ...settings, manager_name: e.target.value })}
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Manager Transfer Phone (E.164 e.g. +9198...)</label>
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
            Manager available for live call transfers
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
          <h3 style={{ margin: 0, fontSize: 16 }}>Gemini Live Voice & Call Opening Script</h3>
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
              Call Opening Script (supports <code>[COMPANY NAME]</code> placeholder)
            </label>
            <textarea
              className="textarea"
              rows={4}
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
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Additional Custom Instructions</label>
            <textarea
              className="textarea"
              rows={3}
              placeholder="Any extra SDZ Foods Products instructions appended to the Master Prompt..."
              value={settings.system_prompt_extra}
              onChange={(e) => setSettings({ ...settings, system_prompt_extra: e.target.value })}
            />
          </div>
        </div>
      </div>
    </form>
  );
};
