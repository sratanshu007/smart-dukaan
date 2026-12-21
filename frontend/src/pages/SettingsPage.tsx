import React, { useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Eye,
  Plus,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { apiRequest } from "../api/client";
import type { Product, StoreSettings } from "../types";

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
  const [products, setProducts] = useState<Product[]>([]);
  const [models, setModels] = useState<string[]>([]);
  const [voices, setVoices] = useState<Array<{ name: string; style: string }>>([]);
  const [freeProviders, setFreeProviders] = useState<Array<{ id: string; label: string }>>([]);
  const [freeTtsVoices, setFreeTtsVoices] = useState<Array<{ name: string; label: string }>>([]);
  const [defaultPrompt, setDefaultPrompt] = useState<string>("");
  const [defaultCatalogue, setDefaultCatalogue] = useState<string>("");
  const [previewText, setPreviewText] = useState<string | null>(null);
  const [showTableCatalogue, setShowTableCatalogue] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Quick inline add-product row
  const [newItemName, setNewItemName] = useState("");
  const [newItemPack, setNewItemPack] = useState("1 CB = 20 pkt");
  const [newItemPrice, setNewItemPrice] = useState("");
  const [addingItem, setAddingItem] = useState(false);

  const loadProducts = async () => {
    const res = await apiRequest<{ products: Product[] }>("/api/admin/products");
    setProducts(res.products);
  };

  useEffect(() => {
    apiRequest<{
      settings: StoreSettings;
      supported_models: string[];
      supported_voices: Array<{ name: string; style: string }>;
      supported_free_llm_providers?: Array<{ id: string; label: string }>;
      supported_free_tts_voices?: Array<{ name: string; label: string }>;
      default_master_prompt?: string;
      default_catalogue_text?: string;
    }>("/api/admin/settings")
      .then((res) => {
        setSettings(res.settings);
        setModels(res.supported_models);
        setVoices(res.supported_voices);
        setFreeProviders(res.supported_free_llm_providers || []);
        setFreeTtsVoices(res.supported_free_tts_voices || []);
        setDefaultPrompt(res.default_master_prompt || "");
        setDefaultCatalogue(res.default_catalogue_text || "");
      })
      .catch(() => {});

    loadProducts().catch(() => {});
  }, []);

  if (!settings) {
    return <div style={{ color: "var(--text-muted)" }}>Loading setup...</div>;
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSavedMsg(null);
    setErrorMsg(null);
    try {
      const res = await apiRequest<{ settings: StoreSettings }>("/api/admin/settings", {
        method: "PATCH",
        body: JSON.stringify(settings),
      });
      setSettings(res.settings);
      setSavedMsg("Saved! Ab sabhi Live Calls aur Free Demo Calls isi Company Name, Prompt aur Catalogue se baat karengi.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  const openPromptPreview = async () => {
    try {
      // Save current edits first so preview reflects latest changes
      await apiRequest<{ settings: StoreSettings }>("/api/admin/settings", {
        method: "PATCH",
        body: JSON.stringify(settings),
      });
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

  const handleAddProduct = async () => {
    const name = newItemName.trim();
    const price = Number(newItemPrice);
    if (!name || Number.isNaN(price) || price < 0) {
      setErrorMsg("Item ka naam aur valid price (₹) daalein.");
      return;
    }
    setAddingItem(true);
    setErrorMsg(null);
    try {
      const sku = `ITEM-${Date.now().toString().slice(-6)}`;
      await apiRequest("/api/admin/products", {
        method: "POST",
        body: JSON.stringify({
          sku,
          name,
          brand: settings.store_name || "Store",
          model: newItemPack.trim() || "1 CB",
          category: "Catalogue",
          price_inr: price,
          discount_percent: 0,
          discount_label: "Tax Included",
          stock_quantity: 500,
        }),
      });
      setNewItemName("");
      setNewItemPrice("");
      await loadProducts();
      setSavedMsg(`"${name}" catalogue mein add ho gaya — AI ab turant iska rate bata sakti hai.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to add item");
    } finally {
      setAddingItem(false);
    }
  };

  const handleUpdateProduct = async (p: Product, patch: { name?: string; model?: string; price_inr?: number }) => {
    setErrorMsg(null);
    try {
      await apiRequest(`/api/admin/products/${p.id}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      await loadProducts();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to update item");
    }
  };

  const handleDeleteProduct = async (id: number, name: string) => {
    if (!window.confirm(`Remove "${name}" from catalogue?`)) return;
    try {
      await apiRequest(`/api/admin/products/${id}`, { method: "DELETE" });
      await loadProducts();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to remove item");
    }
  };

  return (
    <form onSubmit={handleSave} style={{ display: "grid", gap: 18 }}>
      {/* Top Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22, display: "flex", alignItems: "center", gap: 8 }}>
            <Sparkles size={20} color="#0f766e" />
            AI Setup — Sirf Prompt &amp; Catalogue
          </h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Bas Company Name, Prompt aur Items daalein — AI usi ke hisaab se har Live Call &amp; Free Demo Call mein baat karegi.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button type="button" className="btn" onClick={openPromptPreview}>
            <Eye size={15} /> Preview AI Prompt
          </button>
          <button className="btn btn-primary" type="submit" disabled={saving}>
            <Save size={15} /> {saving ? "Saving..." : "Save & Go Live"}
          </button>
        </div>
      </div>

      {savedMsg && (
        <div className="badge badge-success" style={{ padding: "10px 14px", borderRadius: 8, display: "block" }}>
          {savedMsg}
        </div>
      )}
      {errorMsg && (
        <div className="badge badge-danger" style={{ padding: "10px 14px", borderRadius: 8, display: "block" }}>
          {errorMsg}
        </div>
      )}

      {/* Step 1: Company Name, Agent Name & Inbound Greeting */}
      <div className="card card-pad" style={{ display: "grid", gap: 12 }}>
        <div style={{ fontWeight: 700, fontSize: 15, color: "#0f766e" }}>
          1. Company &amp; AI Name
        </div>
        <div className="split-grid">
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>Company / Shop Name</label>
            <input
              className="input"
              value={settings.store_name}
              onChange={(e) => setSettings({ ...settings, store_name: e.target.value })}
              placeholder="e.g. SDZ Foods Products"
            />
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>AI Agent Name</label>
            <input
              className="input"
              value={settings.agent_name || "प्रिया"}
              onChange={(e) => setSettings({ ...settings, agent_name: e.target.value })}
              placeholder="e.g. प्रिया"
            />
          </div>
        </div>
        <div>
          <label style={{ fontSize: 12.5, fontWeight: 600 }}>
            Incoming Call Opening Line (supports <code>[COMPANY NAME]</code>)
          </label>
          <input
            className="input"
            value={settings.greeting_text}
            onChange={(e) => setSettings({ ...settings, greeting_text: e.target.value })}
            placeholder="Namaste! [COMPANY NAME] mein aapka swagat hai..."
          />
        </div>
      </div>

      {/* Step 2: Prompt Editor */}
      <div className="card card-pad" style={{ display: "grid", gap: 12, border: "1px solid #99f6e4", background: "#f0fdfa" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <div style={{ fontWeight: 700, fontSize: 15, color: "#0f766e" }}>
            2. AI Calling Prompt (AI exact isi ke hisaab se baat karegi)
          </div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setSettings({ ...settings, custom_system_prompt: defaultPrompt })}
          >
            <RotateCcw size={13} /> Reset Default Prompt
          </button>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 5, alignItems: "center" }}>
          <span style={{ fontSize: 11.5, color: "#115e59", fontWeight: 600, marginRight: 4 }}>
            Auto-fill tags:
          </span>
          {PLACEHOLDERS.map((tok) => (
            <button
              key={tok}
              type="button"
              className="btn btn-sm"
              style={{ fontSize: 11, padding: "2px 8px", fontFamily: "monospace", background: "#ffffff" }}
              onClick={() => insertPlaceholder(tok)}
            >
              +{tok}
            </button>
          ))}
        </div>

        <textarea
          className="textarea"
          rows={15}
          style={{ fontFamily: "monospace", fontSize: 12.5, lineHeight: 1.55, background: "#ffffff" }}
          value={settings.custom_system_prompt ?? defaultPrompt}
          onChange={(e) => setSettings({ ...settings, custom_system_prompt: e.target.value })}
        />
      </div>

      {/* Step 3: Prompt-Style Catalogue & Rules */}
      <div className="card card-pad" style={{ display: "grid", gap: 12, border: "1px solid #99f6e4", background: "#f0fdfa" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <div>
            <div style={{ fontWeight: 700, fontSize: 15, color: "#0f766e" }}>
              3. Product Catalogue &amp; Rules (Prompt ki tarah seedha yahan likhein/paste karein)
            </div>
            <div style={{ fontSize: 12.5, color: "#115e59", marginTop: 2 }}>
              Jo bhi list, rate, packing ya niyam yahan likhoge, wo turant <code>{"{{product_list}}"}</code> mein call par AI batayegi aur usi hisaab se order legi.
            </div>
          </div>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setSettings({ ...settings, custom_catalogue_text: defaultCatalogue })}
          >
            <RotateCcw size={13} /> Reset Default Catalogue
          </button>
        </div>

        <textarea
          className="textarea"
          rows={14}
          style={{ fontFamily: "monospace", fontSize: 12.5, lineHeight: 1.55, background: "#ffffff" }}
          placeholder={`प्रोडक्ट लिस्ट (यूनिट: CB/कार्टन, रेट ₹ प्रति CB, टैक्स सहित):\n1. Milk Rusk 300gm – 1 CB = 20 pkt – ₹775\n2. ...\n\nनियम: ...`}
          value={settings.custom_catalogue_text ?? defaultCatalogue}
          onChange={(e) => setSettings({ ...settings, custom_catalogue_text: e.target.value })}
        />

        <div style={{ borderTop: "1px solid #ccfbf1", paddingTop: 8 }}>
          <button
            type="button"
            onClick={() => setShowTableCatalogue((s) => !s)}
            style={{
              background: "transparent",
              border: "none",
              cursor: "pointer",
              fontSize: 12.5,
              fontWeight: 600,
              color: "#0f766e",
              display: "flex",
              alignItems: "center",
              gap: 5,
              padding: 0,
            }}
          >
            {showTableCatalogue ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            Optional: Structured Product Table ({products.length} DB SKUs)
          </button>
        </div>

        {showTableCatalogue && (
          <div style={{ display: "grid", gap: 12, background: "#ffffff", padding: 12, borderRadius: 10, border: "1px solid var(--border)" }}>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
              <div style={{ flex: "2 1 200px" }}>
                <label style={{ fontSize: 12, fontWeight: 600 }}>Item Name</label>
                <input
                  className="input"
                  placeholder="e.g. Milk Rusk 300gm"
                  value={newItemName}
                  onChange={(e) => setNewItemName(e.target.value)}
                />
              </div>
              <div style={{ flex: "1 1 150px" }}>
                <label style={{ fontSize: 12, fontWeight: 600 }}>Pack / Unit</label>
                <input
                  className="input"
                  placeholder="e.g. 1 CB = 20 pkt"
                  value={newItemPack}
                  onChange={(e) => setNewItemPack(e.target.value)}
                />
              </div>
              <div style={{ flex: "0 1 120px" }}>
                <label style={{ fontSize: 12, fontWeight: 600 }}>Rate (₹)</label>
                <input
                  className="input"
                  type="number"
                  min="0"
                  placeholder="775"
                  value={newItemPrice}
                  onChange={(e) => setNewItemPrice(e.target.value)}
                />
              </div>
              <button
                type="button"
                className="btn btn-primary"
                disabled={addingItem}
                onClick={() => handleAddProduct().catch(() => {})}
              >
                <Plus size={15} /> {addingItem ? "Adding..." : "Add Item"}
              </button>
            </div>

            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Item Name</th>
                    <th>Pack / Unit</th>
                    <th style={{ width: 130 }}>Rate (₹)</th>
                    <th style={{ width: 60 }}></th>
                  </tr>
                </thead>
                <tbody>
                  {products.map((p) => (
                    <tr key={p.id}>
                      <td>
                        <input
                          className="input"
                          style={{ padding: "6px 8px", fontSize: 13 }}
                          defaultValue={p.name}
                          onBlur={(e) => {
                            const v = e.target.value.trim();
                            if (v && v !== p.name) handleUpdateProduct(p, { name: v });
                          }}
                        />
                      </td>
                      <td>
                        <input
                          className="input"
                          style={{ padding: "6px 8px", fontSize: 13 }}
                          defaultValue={p.model}
                          onBlur={(e) => {
                            const v = e.target.value.trim();
                            if (v && v !== p.model) handleUpdateProduct(p, { model: v });
                          }}
                        />
                      </td>
                      <td>
                        <input
                          className="input"
                          type="number"
                          min="0"
                          style={{ padding: "6px 8px", fontSize: 13 }}
                          defaultValue={p.selling_price_inr}
                          onBlur={(e) => {
                            const v = Number(e.target.value);
                            if (!Number.isNaN(v) && v >= 0 && v !== p.selling_price_inr) {
                              handleUpdateProduct(p, { price_inr: v });
                            }
                          }}
                        />
                      </td>
                      <td style={{ textAlign: "right" }}>
                        <button
                          type="button"
                          className="btn btn-sm"
                          title="Delete item"
                          onClick={() => handleDeleteProduct(p.id, p.name)}
                        >
                          <Trash2 size={13} color="#b91c1c" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Collapsible Advanced Settings */}
      <div className="card">
        <button
          type="button"
          onClick={() => setShowAdvanced((s) => !s)}
          style={{
            width: "100%",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            padding: "14px 18px",
            background: "transparent",
            border: "none",
            cursor: "pointer",
            fontWeight: 600,
            fontSize: 14,
            color: "var(--text-secondary)",
          }}
        >
          <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
            {showAdvanced ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
            Advanced Settings (Optional — Voice, Groq Key, Manager Transfer, Company Info)
          </span>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            {showAdvanced ? "Hide" : "Show"}
          </span>
        </button>

        {showAdvanced && (
          <div style={{ padding: "0 18px 18px", display: "grid", gap: 16, borderTop: "1px solid var(--border)" }}>
            <div className="split-grid" style={{ paddingTop: 14 }}>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Voice Engine Mode</label>
                <select
                  className="select"
                  value={settings.voice_engine_mode || "gemini_live"}
                  onChange={(e) => setSettings({ ...settings, voice_engine_mode: e.target.value })}
                >
                  <option value="gemini_live">Gemini 4 Live Native Audio (Real-time Streaming — Recommended)</option>
                  <option value="free_demo">₹0 Free Mode (Groq / Built-in + Edge-TTS + Record STT)</option>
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
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Groq Free API Key (optional)</label>
                <input
                  className="input"
                  type="password"
                  placeholder="gsk_... (free at console.groq.com)"
                  value={settings.groq_api_key || ""}
                  onChange={(e) => setSettings({ ...settings, groq_api_key: e.target.value })}
                />
              </div>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Free TTS Voice</label>
                <select
                  className="select"
                  value={settings.free_tts_voice || "hi-IN-SwaraNeural"}
                  onChange={(e) => setSettings({ ...settings, free_tts_voice: e.target.value })}
                >
                  {(freeTtsVoices.length
                    ? freeTtsVoices
                    : [{ name: "hi-IN-SwaraNeural", label: "Swara (Hindi Female)" }]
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
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Free STT Language</label>
                <select
                  className="select"
                  value={settings.free_stt_language || "hi-IN"}
                  onChange={(e) => setSettings({ ...settings, free_stt_language: e.target.value })}
                >
                  <option value="hi-IN">Hindi / Hinglish (hi-IN)</option>
                  <option value="en-IN">Indian English (en-IN)</option>
                </select>
              </div>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Free TTS Provider</label>
                <select
                  className="select"
                  value={settings.free_tts_provider || "edge_tts"}
                  onChange={(e) => setSettings({ ...settings, free_tts_provider: e.target.value })}
                >
                  <option value="edge_tts">Edge Neural TTS (Free Hindi Voice)</option>
                  <option value="browser_tts">Browser speechSynthesis (Offline Fallback)</option>
                </select>
              </div>
            </div>

            <div className="split-grid">
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Ollama Local URL &amp; Model (optional)</label>
                <div style={{ display: "flex", gap: 6 }}>
                  <input
                    className="input"
                    value={settings.ollama_base_url || "http://localhost:11434"}
                    onChange={(e) => setSettings({ ...settings, ollama_base_url: e.target.value })}
                  />
                  <input
                    className="input"
                    style={{ maxWidth: 140 }}
                    value={settings.ollama_model || "qwen2.5:3b"}
                    onChange={(e) => setSettings({ ...settings, ollama_model: e.target.value })}
                  />
                </div>
              </div>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Inbound Greeting (Optional override)</label>
                <input
                  className="input"
                  value={settings.greeting_text}
                  onChange={(e) => setSettings({ ...settings, greeting_text: e.target.value })}
                />
              </div>
            </div>

            <div className="split-grid">
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Manager Transfer Phone (E.164)</label>
                <input
                  className="input"
                  placeholder="+9198XXXXXXXX"
                  value={settings.manager_phone}
                  onChange={(e) => setSettings({ ...settings, manager_phone: e.target.value })}
                />
              </div>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Owner Alert Phone (WhatsApp / SMS)</label>
                <input
                  className="input"
                  placeholder="+9198XXXXXXXX"
                  value={settings.owner_phone}
                  onChange={(e) => setSettings({ ...settings, owner_phone: e.target.value })}
                />
              </div>
            </div>

            <div className="split-grid">
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Business Hours</label>
                <input
                  className="input"
                  value={settings.opening_hours}
                  onChange={(e) => setSettings({ ...settings, opening_hours: e.target.value })}
                />
              </div>
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Office Address</label>
                <input
                  className="input"
                  value={settings.address}
                  onChange={(e) => setSettings({ ...settings, address: e.target.value })}
                />
              </div>
            </div>

            <div className="split-grid">
              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Gemini Live Model (only if paid mode)</label>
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
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Gemini Live Voice (only if paid mode)</label>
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
            </div>

            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600 }}>Extra Instructions (Optional)</label>
              <textarea
                className="textarea"
                rows={2}
                value={settings.system_prompt_extra}
                onChange={(e) => setSettings({ ...settings, system_prompt_extra: e.target.value })}
              />
            </div>

            <div style={{ display: "flex", gap: 18, flexWrap: "wrap" }}>
              <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={settings.manager_available}
                  onChange={(e) => setSettings({ ...settings, manager_available: e.target.checked })}
                />
                Manager Live Transfer
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={settings.whatsapp_enabled}
                  onChange={(e) => setSettings({ ...settings, whatsapp_enabled: e.target.checked })}
                />
                WhatsApp Alerts
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={settings.sms_enabled}
                  onChange={(e) => setSettings({ ...settings, sms_enabled: e.target.checked })}
                />
                SMS Alerts
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={settings.recording_notice_enabled}
                  onChange={(e) =>
                    setSettings({ ...settings, recording_notice_enabled: e.target.checked })
                  }
                />
                Recording Notice
              </label>
            </div>
          </div>
        )}
      </div>

      {/* Rendered Prompt Preview Modal */}
      {previewText && (
        <div className="modal-backdrop">
          <div className="modal-card card-pad" style={{ maxWidth: 820 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
              <h3 style={{ margin: 0 }}>Live Rendered Prompt Preview</h3>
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
    </form>
  );
};
