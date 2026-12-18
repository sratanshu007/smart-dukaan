import React, { useRef, useState } from "react";
import { CheckCircle2, Copy, Mic, MicOff, PhoneCall, Radio } from "lucide-react";
import { wsUrl } from "../api/client";
import type { SystemStatus } from "../types";

interface Props {
  status: SystemStatus | null;
  onRefreshStatus: () => void;
}

export const DiagnosticsPage: React.FC<Props> = ({ status, onRefreshStatus }) => {
  const [diagActive, setDiagActive] = useState(false);
  const [diagLog, setDiagLog] = useState<string[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const nextPlayTimeRef = useRef<number>(0);

  const publicUrl = status?.plivo.compliance.public_base_url || window.location.origin;

  const appendLog = (line: string) => {
    setDiagLog((prev) => [...prev.slice(-30), `${new Date().toLocaleTimeString()} · ${line}`]);
  };

  const copyText = (val: string) => {
    navigator.clipboard.writeText(val).catch(() => {});
  };

  const startAudioLoopbackDiagnostic = async () => {
    try {
      const ws = new WebSocket(wsUrl("/api/admin/ws/diagnostic-voice"));
      wsRef.current = ws;

      const media = await navigator.mediaDevices.getUserMedia({
        audio: { sampleRate: 16000, channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      streamRef.current = media;

      const ctx = new AudioContext({ sampleRate: 16000 });
      audioCtxRef.current = ctx;
      nextPlayTimeRef.current = ctx.currentTime;

      ws.onopen = () => {
        setDiagActive(true);
        appendLog("Diagnostic audio bridge opened (Plivo JSON audio/x-l16;rate=16000 protocol)");
        ws.send(
          JSON.stringify({
            event: "start",
            start: {
              streamId: "diag-stream-1",
              mediaFormat: { encoding: "audio/x-l16", sampleRate: 16000 },
            },
          })
        );
      };

      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.event === "playAudio" && msg.media?.payload && audioCtxRef.current) {
          const bin = atob(msg.media.payload);
          const bytes = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
          const pcm = new Int16Array(bytes.buffer);
          const f32 = new Float32Array(pcm.length);
          for (let i = 0; i < pcm.length; i++) f32[i] = pcm[i] / 32768;

          const sr = Number(msg.media.sampleRate || 16000);
          const buf = audioCtxRef.current.createBuffer(1, f32.length, sr);
          buf.copyToChannel(f32, 0);
          const src = audioCtxRef.current.createBufferSource();
          src.buffer = buf;
          src.connect(audioCtxRef.current.destination);
          const startAt = Math.max(audioCtxRef.current.currentTime, nextPlayTimeRef.current);
          src.start(startAt);
          nextPlayTimeRef.current = startAt + buf.duration;
        } else if (msg.event === "clearAudio") {
          appendLog("Barge-in clearAudio signal received from Gemini");
          if (audioCtxRef.current) {
            nextPlayTimeRef.current = audioCtxRef.current.currentTime;
          }
        }
      };

      ws.onclose = () => {
        appendLog("Diagnostic stream closed.");
        stopDiagnostic();
      };

      const source = ctx.createMediaStreamSource(media);
      const processor = ctx.createScriptProcessor(1024, 1, 1);
      processor.onaudioprocess = (e) => {
        if (ws.readyState !== WebSocket.OPEN) return;
        const input = e.inputBuffer.getChannelData(0);
        const pcm16 = new Int16Array(input.length);
        for (let i = 0; i < input.length; i++) {
          const s = Math.max(-1, Math.min(1, input[i]));
          pcm16[i] = s < 0 ? s * 32768 : s * 32767;
        }
        const bytes = new Uint8Array(pcm16.buffer);
        let binary = "";
        for (let i = 0; i < bytes.byteLength; i++) binary += String.fromCharCode(bytes[i]);
        ws.send(
          JSON.stringify({
            event: "media",
            media: { payload: btoa(binary) },
          })
        );
      };
      source.connect(processor);
      processor.connect(ctx.destination);
    } catch (err) {
      appendLog(`Error: ${err instanceof Error ? err.message : String(err)}`);
      stopDiagnostic();
    }
  };

  const stopDiagnostic = () => {
    setDiagActive(false);
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ event: "stop" }));
      wsRef.current.close();
    }
    wsRef.current = null;
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    audioCtxRef.current?.close().catch(() => {});
    audioCtxRef.current = null;
  };

  const endpoints = [
    { label: "Incoming Call Answer Webhook (POST)", value: `${publicUrl}/api/plivo/answer` },
    { label: "Outgoing Call Answer Webhook (POST)", value: `${publicUrl}/api/plivo/outbound-answer` },
    { label: "Outgoing Ring Status Webhook (POST)", value: `${publicUrl}/api/plivo/ring` },
    { label: "Call Hangup / Missed Webhook (POST)", value: `${publicUrl}/api/plivo/hangup` },
    {
      label: "Plivo Bidirectional Audio WebSocket",
      value: `${publicUrl.replace(/^http/, "ws")}/api/plivo/ws/stream`,
    },
  ];

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Telephony Setup & Audio Pipeline Diagnostics</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Plivo India PSTN webhook configuration, KYC verification checklist, and live Plivo-protocol audio diagnostics
          </p>
        </div>
        <button className="btn" onClick={onRefreshStatus}>
          Re-check Gemini & Plivo Connections
        </button>
      </div>

      <div className="split-grid" style={{ alignItems: "start" }}>
        <div className="card card-pad">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <PhoneCall size={18} color="#0f766e" />
            <h3 style={{ margin: 0, fontSize: 16 }}>Plivo Application Webhook URLs</h3>
          </div>
          <p style={{ fontSize: 13, color: "var(--text-secondary)", marginTop: 0 }}>
            Paste these exact endpoints into your Plivo Console Application attached to your KYC-approved Indian Plivo phone number:
          </p>

          <div style={{ display: "grid", gap: 10 }}>
            {endpoints.map((ep) => (
              <div
                key={ep.label}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: 9,
                  padding: "10px 12px",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 10,
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: "var(--text-muted)" }}>{ep.label}</div>
                  <code style={{ fontSize: 12.5, wordBreak: "break-all" }}>{ep.value}</code>
                </div>
                <button className="btn btn-sm" onClick={() => copyText(ep.value)}>
                  <Copy size={13} />
                </button>
              </div>
            ))}
          </div>

          <div style={{ marginTop: 18, paddingTop: 14, borderTop: "1px solid var(--border)" }}>
            <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 8 }}>Configuration Readiness</div>
            <div style={{ display: "grid", gap: 7, fontSize: 13 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <CheckCircle2 size={15} color={status?.gemini.connected ? "#15803d" : "#b45309"} />
                Gemini Live API: {status?.gemini.connected ? "Ready" : status?.gemini.message}
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <CheckCircle2 size={15} color={status?.plivo.connected ? "#15803d" : "#b45309"} />
                Plivo Account & DID: {status?.plivo.connected ? "Ready" : status?.plivo.message}
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <CheckCircle2
                  size={15}
                  color={status?.plivo.compliance.https_webhook_url_ready ? "#15803d" : "#b45309"}
                />
                Public HTTPS Tunnel/Domain:{" "}
                {status?.plivo.compliance.https_webhook_url_ready
                  ? status.plivo.compliance.public_base_url
                  : "Set PUBLIC_BASE_URL to https://... for live Plivo calls"}
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <CheckCircle2
                  size={15}
                  color={status?.plivo.compliance.outbound_ready ? "#15803d" : "#b45309"}
                />
                Outgoing PSTN + AI Calling:{" "}
                {status?.plivo.compliance.outbound_ready
                  ? "Ready (Plivo DID + HTTPS webhooks + Gemini Live active)"
                  : "Requires PLIVO_AUTH_ID/TOKEN, PLIVO_PHONE_NUMBER, GEMINI_API_KEY & https:// PUBLIC_BASE_URL"}
              </div>
            </div>
          </div>

          <div style={{ marginTop: 16, padding: 12, borderRadius: 10, background: "#f8fafc", border: "1px solid var(--border)", fontSize: 12.5, color: "var(--text-secondary)" }}>
            <strong style={{ color: "var(--text-primary)" }}>How Incoming & Outgoing Calls Work:</strong>
            <ol style={{ margin: "6px 0 0", paddingLeft: 18, display: "grid", gap: 4 }}>
              <li><strong>Incoming:</strong> Customer dials <code>PLIVO_PHONE_NUMBER</code> → Plivo hits <code>/api/plivo/answer</code> → connects real-time Gemini Live voice & bakery catalogue.</li>
              <li><strong>Outgoing:</strong> Click <em>Make Outgoing Call</em> in Calls or <em>Call via AI</em> on any order/callback → backend calls Plivo <code>calls.create</code> → customer picks up → Plivo hits <code>/api/plivo/outbound-answer</code> → AI greets specifically for that purpose and notes every customer response (even outside catalogue).</li>
            </ol>
          </div>
        </div>

        <div className="card card-pad">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
            <Radio size={18} color="#ea580c" />
            <h3 style={{ margin: 0, fontSize: 16 }}>Admin Audio Pipeline Diagnostic</h3>
          </div>
          <p style={{ fontSize: 13, color: "var(--text-secondary)", marginTop: 0 }}>
            Diagnostic tool only (primary product is real incoming & outgoing PSTN telephone calls via Plivo). Streams 16kHz PCM16 over Plivo WebSocket JSON framing to test SDZ Foods Products Bakery Hindi/Hinglish customer care, order booking, custom request noting, complaint logging, and approved catalog lookups.
          </p>

          <div style={{ display: "flex", gap: 10, marginBottom: 14 }}>
            {!diagActive ? (
              <button
                className="btn btn-primary"
                disabled={!status?.gemini.connected}
                onClick={startAudioLoopbackDiagnostic}
              >
                <Mic size={15} /> Start Voice Pipeline Diagnostic
              </button>
            ) : (
              <button className="btn btn-danger" onClick={stopDiagnostic}>
                <MicOff size={15} /> Stop Diagnostic
              </button>
            )}
          </div>

          <div
            style={{
              background: "#0f172a",
              color: "#e2e8f0",
              borderRadius: 10,
              padding: 12,
              minHeight: 160,
              maxHeight: 260,
              overflowY: "auto",
              fontFamily: "monospace",
              fontSize: 12,
            }}
          >
            {diagLog.length ? (
              diagLog.map((l, idx) => <div key={idx}>{l}</div>)
            ) : (
              <div style={{ color: "#94a3b8" }}>
                Diagnostic logs will appear here when running a pipeline test.
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
