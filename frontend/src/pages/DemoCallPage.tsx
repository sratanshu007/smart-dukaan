import React, { useEffect, useRef, useState } from "react";
import {
  Copy,
  Eye,
  Mic,
  MicOff,
  PhoneCall,
  PhoneOff,
  Send,
  Sparkles,
  Volume2,
  VolumeX,
} from "lucide-react";
import { apiRequest, getToken } from "../api/client";
import type { Distributor, DistributorReportJson } from "../types";

export interface DemoCallDraft {
  distributor_id?: number | null;
  distributor_name: string;
  distributor_city: string;
  phone_number: string;
}

interface ChatMsg {
  speaker: "assistant" | "caller" | "system";
  text: string;
  provider?: string;
  time: string;
}

interface Props {
  initialDraft?: DemoCallDraft | null;
  onClearDraft?: () => void;
  onOpenCallsTab?: () => void;
}

export const DemoCallPage: React.FC<Props> = ({
  initialDraft,
  onClearDraft,
  onOpenCallsTab,
}) => {
  const [distributors, setDistributors] = useState<Distributor[]>([]);
  const [selectedDistId, setSelectedDistId] = useState<string>("");
  const [distName, setDistName] = useState("Sharma Traders");
  const [distCity, setDistCity] = useState("Kanpur");
  const [distPhone, setDistPhone] = useState("+919999999999");
  const [direction, setDirection] = useState<"outbound" | "inbound">("outbound");

  const [callId, setCallId] = useState<number | null>(null);
  const [activeCompany, setActiveCompany] = useState<string>("");
  const [activeAgent, setActiveAgent] = useState<string>("प्रिया");
  const [ttsVoice, setTtsVoice] = useState<string>("hi-IN-SwaraNeural");
  const [sttLang, setSttLang] = useState<string>("hi-IN");
  const [renderedPrompt, setRenderedPrompt] = useState<string>("");
  const [showPrompt, setShowPrompt] = useState(false);

  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [report, setReport] = useState<DistributorReportJson | null>(null);
  const [savedCode, setSavedCode] = useState<string | null>(null);
  const [inputText, setInputText] = useState("");
  const [busy, setBusy] = useState(false);
  const [muted, setMuted] = useState(false);
  const [listening, setListening] = useState(false);
  const [lastTtsMode, setLastTtsMode] = useState<string>("Ready (Free TTS)");
  const [error, setError] = useState<string | null>(null);

  const recognitionRef = useRef<any>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    apiRequest<{ distributors: Distributor[] }>("/api/admin/distributors")
      .then((res) => setDistributors(res.distributors))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (initialDraft) {
      setSelectedDistId(initialDraft.distributor_id ? String(initialDraft.distributor_id) : "");
      setDistName(initialDraft.distributor_name || "Sharma Traders");
      setDistCity(initialDraft.distributor_city || "");
      setDistPhone(initialDraft.phone_number || "+919999999999");
      onClearDraft?.();
    }
  }, [initialDraft, onClearDraft]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    return () => {
      stopListening();
      audioRef.current?.pause();
      window.speechSynthesis?.cancel();
    };
  }, []);

  const nowTime = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  const speakBrowserFallback = (text: string) => {
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = sttLang || "hi-IN";
    const voices = window.speechSynthesis.getVoices();
    const preferred =
      voices.find((v) => v.lang.toLowerCase().startsWith("hi")) ||
      voices.find((v) => v.lang.toLowerCase().startsWith("en-in"));
    if (preferred) utter.voice = preferred;
    utter.rate = 1.02;
    setLastTtsMode("Browser Free TTS (speechSynthesis)");
    window.speechSynthesis.speak(utter);
  };

  const speakText = async (text: string, voiceOverride?: string) => {
    if (muted || !text.trim()) return;
    try {
      const token = getToken();
      const resp = await fetch("/api/admin/demo/tts", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ text, voice: voiceOverride || ttsVoice }),
      });
      if (!resp.ok) {
        speakBrowserFallback(text);
        return;
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      if (audioRef.current) {
        audioRef.current.pause();
      }
      const audio = new Audio(url);
      audioRef.current = audio;
      setLastTtsMode(`Edge Neural Free TTS (${voiceOverride || ttsVoice})`);
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play().catch(() => speakBrowserFallback(text));
    } catch {
      speakBrowserFallback(text);
    }
  };

  const startCall = async () => {
    setError(null);
    setSavedCode(null);
    setBusy(true);
    try {
      const res = await apiRequest<{
        call_session_id: number;
        company_name: string;
        agent_name: string;
        distributor_name: string;
        distributor_city: string;
        opening_line: string;
        rendered_prompt_preview: string;
        report_json: DistributorReportJson;
        tts_voice: string;
        stt_language: string;
      }>("/api/admin/demo/call/start", {
        method: "POST",
        body: JSON.stringify({
          distributor_id: selectedDistId ? Number(selectedDistId) : null,
          distributor_name: distName,
          distributor_city: distCity,
          phone_number: distPhone,
          direction,
          call_purpose: "morning_order_call",
        }),
      });
      setCallId(res.call_session_id);
      setActiveCompany(res.company_name);
      setActiveAgent(res.agent_name);
      setTtsVoice(res.tts_voice || "hi-IN-SwaraNeural");
      setSttLang(res.stt_language || "hi-IN");
      setRenderedPrompt(res.rendered_prompt_preview);
      setReport(res.report_json);
      setMessages([
        {
          speaker: "system",
          text: `Connected (₹0 Free Mode) · Company: ${res.company_name} · Prompt & live catalogue loaded from Dashboard.`,
          time: nowTime(),
        },
        {
          speaker: "assistant",
          text: res.opening_line,
          time: nowTime(),
        },
      ]);
      await speakText(res.opening_line, res.tts_voice);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start free demo call");
    } finally {
      setBusy(false);
    }
  };

  const sendTurn = async (textToSend: string) => {
    const clean = textToSend.trim();
    if (!clean || !callId || busy) return;
    setInputText("");
    setError(null);
    setMessages((prev) => [...prev, { speaker: "caller", text: clean, time: nowTime() }]);
    setBusy(true);
    try {
      const res = await apiRequest<{
        reply_text: string;
        should_end_call: boolean;
        provider_used: string;
        report_json: DistributorReportJson;
      }>(`/api/admin/demo/call/${callId}/turn`, {
        method: "POST",
        body: JSON.stringify({ user_text: clean }),
      });
      setReport(res.report_json);
      setMessages((prev) => [
        ...prev,
        {
          speaker: "assistant",
          text: res.reply_text,
          provider: res.provider_used,
          time: nowTime(),
        },
      ]);
      await speakText(res.reply_text);
      if (res.should_end_call) {
        await endCall("ai_completed");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to process message");
    } finally {
      setBusy(false);
    }
  };

  const endCall = async (reason = "demo_completed") => {
    stopListening();
    if (!callId) return;
    setBusy(true);
    try {
      const res = await apiRequest<{
        saved_enquiry_code: string | null;
        report_json: DistributorReportJson;
      }>(`/api/admin/demo/call/${callId}/end`, {
        method: "POST",
        body: JSON.stringify({ reason }),
      });
      setReport(res.report_json);
      setSavedCode(res.saved_enquiry_code);
      setMessages((prev) => [
        ...prev,
        {
          speaker: "system",
          text: `Call ended & saved to database.${res.saved_enquiry_code ? ` Enquiry/Order ID: ${res.saved_enquiry_code}` : ""}`,
          time: nowTime(),
        },
      ]);
      setCallId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to end call");
    } finally {
      setBusy(false);
    }
  };

  const startListening = () => {
    const SpeechRec = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRec) {
      setError("Browser Speech Recognition not supported here — please use Chrome/Edge or type below.");
      return;
    }
    try {
      const rec = new SpeechRec();
      rec.lang = sttLang || "hi-IN";
      rec.interimResults = false;
      rec.maxAlternatives = 1;
      rec.onstart = () => setListening(true);
      rec.onend = () => setListening(false);
      rec.onerror = (e: any) => {
        setListening(false);
        if (e.error !== "no-speech") {
          setError(`Mic STT error: ${e.error}`);
        }
      };
      rec.onresult = (e: any) => {
        const transcript = e.results?.[0]?.[0]?.transcript || "";
        if (transcript.trim()) {
          sendTurn(transcript.trim()).catch(() => {});
        }
      };
      recognitionRef.current = rec;
      rec.start();
    } catch {
      setListening(false);
    }
  };

  const stopListening = () => {
    try {
      recognitionRef.current?.stop();
    } catch {
      // ignore
    }
    setListening(false);
  };

  const copyJson = () => {
    if (!report) return;
    navigator.clipboard.writeText(JSON.stringify(report, null, 2)).catch(() => {});
  };

  const quickReplies = [
    "Milk Rusk 10 carton chahiye",
    "Milk Rusk 300gm 10 CB kal tak",
    "Suji Rusk 350gm 5 CB aur Jeera Khari 3 CB",
    "Haan sahi hai confirm kar do",
    "Aaj koi order nahi hai",
    "Abhi busy hoon 4 baje call karo",
    "Pichli delivery late thi complaint hai",
  ];

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18, flexWrap: "wrap", gap: 10 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22, display: "flex", alignItems: "center", gap: 8 }}>
            <Sparkles size={20} color="#0f766e" />
            Free Voice Demo Call (₹0 Brain · Free STT · Free TTS)
          </h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Test your live Dashboard Prompt, Company Name &amp; Product Catalogue right in your browser — no paid API key or Plivo needed!
          </p>
        </div>

        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn" onClick={() => setMuted((m) => !m)}>
            {muted ? <VolumeX size={15} /> : <Volume2 size={15} />}
            {muted ? "Speaker Muted" : "Speaker On"}
          </button>
          {renderedPrompt && (
            <button className="btn" onClick={() => setShowPrompt((s) => !s)}>
              <Eye size={15} /> {showPrompt ? "Hide Active Prompt" : "View Active Prompt"}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="badge badge-danger" style={{ display: "block", marginBottom: 12, padding: "10px 14px", borderRadius: 8 }}>
          {error}
        </div>
      )}

      {showPrompt && renderedPrompt && (
        <div className="card card-pad" style={{ marginBottom: 16, background: "#f8fafc" }}>
          <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 6 }}>
            Exact Prompt Loaded Into This Call (Live from Dashboard Settings &amp; Catalogue)
          </div>
          <pre
            style={{
              margin: 0,
              maxHeight: 240,
              overflowY: "auto",
              whiteSpace: "pre-wrap",
              fontSize: 12,
              fontFamily: "monospace",
              color: "#1e293b",
            }}
          >
            {renderedPrompt}
          </pre>
        </div>
      )}

      <div className="split-grid" style={{ alignItems: "start" }}>
        {/* Left: Call Setup + Conversation */}
        <div className="card card-pad" style={{ display: "grid", gap: 14 }}>
          {!callId && (
            <div style={{ display: "grid", gap: 10, paddingBottom: 12, borderBottom: "1px solid var(--border)" }}>
              <div style={{ fontWeight: 700, fontSize: 14 }}>Select Distributor / Call Details</div>
              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12, fontWeight: 600 }}>Saved Distributor (optional)</label>
                  <select
                    className="select"
                    value={selectedDistId}
                    onChange={(e) => {
                      const val = e.target.value;
                      setSelectedDistId(val);
                      const d = distributors.find((x) => String(x.id) === val);
                      if (d) {
                        setDistName(d.name);
                        setDistCity([d.city, d.area].filter(Boolean).join(", "));
                        setDistPhone(d.phone_number);
                      }
                    }}
                  >
                    <option value="">-- Custom Demo Caller --</option>
                    {distributors.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name} ({d.city || "India"})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label style={{ fontSize: 12, fontWeight: 600 }}>Call Type</label>
                  <select
                    className="select"
                    value={direction}
                    onChange={(e) => setDirection(e.target.value as "outbound" | "inbound")}
                  >
                    <option value="outbound">Morning Outbound Distributor Call</option>
                    <option value="inbound">Incoming Customer Call</option>
                  </select>
                </div>
              </div>

              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12, fontWeight: 600 }}>Distributor Name</label>
                  <input
                    className="input"
                    value={distName}
                    onChange={(e) => setDistName(e.target.value)}
                    placeholder="e.g. Sharma Traders"
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12, fontWeight: 600 }}>City / Area</label>
                  <input
                    className="input"
                    value={distCity}
                    onChange={(e) => setDistCity(e.target.value)}
                    placeholder="e.g. Kanpur"
                  />
                </div>
              </div>

              <button
                className="btn btn-primary"
                disabled={busy}
                onClick={() => startCall().catch(() => {})}
                style={{ justifyContent: "center", padding: "12px 16px", fontSize: 14.5 }}
              >
                <PhoneCall size={16} /> {busy ? "Starting Demo Call..." : "Start Free Voice Demo Call"}
              </button>
            </div>
          )}

          {callId && (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "10px 12px", borderRadius: 10, background: "#ecfdf5", border: "1px solid #a7f3d0" }}>
              <div>
                <div style={{ fontWeight: 700, fontSize: 13.5, color: "#065f46" }}>
                  Live Call #{callId} · {activeAgent} ({activeCompany}) → {distName} जी
                </div>
                <div style={{ fontSize: 11.5, color: "#047857" }}>
                  TTS: {lastTtsMode} · STT: Browser Web Speech ({sttLang})
                </div>
              </div>
              <button className="btn btn-danger btn-sm" onClick={() => endCall("user_hangup")}>
                <PhoneOff size={14} /> End &amp; Save
              </button>
            </div>
          )}

          {/* Transcript Box */}
          <div
            style={{
              minHeight: 280,
              maxHeight: 380,
              overflowY: "auto",
              border: "1px solid var(--border)",
              borderRadius: 10,
              padding: 12,
              background: "#f8fafc",
              display: "grid",
              gap: 10,
              alignContent: "start",
            }}
          >
            {messages.length === 0 ? (
              <div style={{ color: "var(--text-muted)", fontSize: 13, textAlign: "center", paddingTop: 90 }}>
                Click <strong>Start Free Voice Demo Call</strong> to talk live with Priya using your current Dashboard prompt &amp; catalogue.
              </div>
            ) : (
              messages.map((m, i) => (
                <div
                  key={i}
                  style={{
                    justifySelf: m.speaker === "caller" ? "end" : m.speaker === "system" ? "center" : "start",
                    maxWidth: m.speaker === "system" ? "100%" : "85%",
                    padding: m.speaker === "system" ? "5px 10px" : "10px 13px",
                    borderRadius: 12,
                    fontSize: m.speaker === "system" ? 11.5 : 13.5,
                    background:
                      m.speaker === "caller"
                        ? "#0f766e"
                        : m.speaker === "system"
                        ? "#e2e8f0"
                        : "#ffffff",
                    color: m.speaker === "caller" ? "#ffffff" : m.speaker === "system" ? "#475569" : "#0f172a",
                    border: m.speaker === "assistant" ? "1px solid var(--border)" : "none",
                  }}
                >
                  <div>{m.text}</div>
                  <div style={{ fontSize: 10.5, opacity: 0.7, marginTop: 4 }}>
                    {m.speaker === "assistant" ? activeAgent : m.speaker === "caller" ? distName : "System"} · {m.time}
                    {m.provider ? ` · ${m.provider}` : ""}
                  </div>
                </div>
              ))
            )}
            <div ref={chatEndRef} />
          </div>

          {/* Controls when active */}
          {callId && (
            <>
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  className={`btn ${listening ? "btn-danger" : ""}`}
                  onClick={listening ? stopListening : startListening}
                  disabled={busy}
                  title="Speak using Free Browser STT"
                >
                  {listening ? <MicOff size={15} /> : <Mic size={15} />}
                  {listening ? "Stop Mic" : "Speak (Free STT)"}
                </button>
                <input
                  className="input"
                  style={{ flex: 1 }}
                  placeholder="Type or speak distributor reply in Hindi / Hinglish / English..."
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      sendTurn(inputText).catch(() => {});
                    }
                  }}
                />
                <button
                  className="btn btn-primary"
                  disabled={busy || !inputText.trim()}
                  onClick={() => sendTurn(inputText).catch(() => {})}
                >
                  <Send size={15} />
                </button>
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {quickReplies.map((q) => (
                  <button
                    key={q}
                    type="button"
                    className="btn btn-sm"
                    style={{ fontSize: 11.5 }}
                    disabled={busy}
                    onClick={() => sendTurn(q).catch(() => {})}
                  >
                    {q}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>

        {/* Right: Live Post-Call Owner JSON Report */}
        <div className="card card-pad" style={{ display: "grid", gap: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h3 style={{ margin: 0, fontSize: 16 }}>Live Owner JSON Report</h3>
            {report && (
              <button className="btn btn-sm" onClick={copyJson}>
                <Copy size={13} /> Copy JSON
              </button>
            )}
          </div>
          <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-muted)" }}>
            Updates automatically as the call progresses and saves to <strong>Calls &amp; JSON Reports</strong> when ended.
          </p>

          {savedCode && (
            <div className="badge badge-success" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 12px", borderRadius: 8 }}>
              <span>Saved as {savedCode}</span>
              {onOpenCallsTab && (
                <button className="btn btn-sm" onClick={onOpenCallsTab}>
                  Open Calls
                </button>
              )}
            </div>
          )}

          <pre
            style={{
              margin: 0,
              background: "#0f172a",
              color: "#e2e8f0",
              borderRadius: 10,
              padding: 14,
              minHeight: 300,
              maxHeight: 460,
              overflowY: "auto",
              fontSize: 12.5,
              fontFamily: "monospace",
            }}
          >
            {report
              ? JSON.stringify(report, null, 2)
              : JSON.stringify(
                  {
                    date: "today",
                    distributor_name: distName,
                    city: distCity,
                    call_status: "waiting_to_start",
                    order_received: false,
                    order_items: [],
                    callback_time: "",
                    complaint: "",
                    questions_to_answer: "",
                    summary: "",
                  },
                  null,
                  2
                )}
          </pre>
        </div>
      </div>
    </div>
  );
};
