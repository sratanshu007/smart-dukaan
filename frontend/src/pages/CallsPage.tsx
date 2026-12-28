import React, { useEffect, useRef, useState } from "react";
import { Copy, Phone, PhoneOff, PhoneOutgoing, Radio, Search, Wrench, X } from "lucide-react";
import { apiRequest } from "../api/client";
import type { OutboundCallDraft } from "../App";
import type { CallSession, CustomerEnquiry, SystemStatus, TranscriptTurn } from "../types";
import { statusBadge } from "./OverviewPage";

interface Props {
  selectedCallId: number | null;
  onSelectCall: (id: number | null) => void;
  outboundDraft?: OutboundCallDraft | null;
  onClearOutboundDraft?: () => void;
  status?: SystemStatus | null;
}

const CALL_FILTERS: Array<{ key: string; label: string }> = [
  { key: "all", label: "All Calls" },
  { key: "active", label: "Active" },
  { key: "order", label: "CB Orders" },
  { key: "custom_request", label: "Out-of-List / Custom" },
  { key: "wholesale_lead", label: "Wholesale / Bulk" },
  { key: "complaint", label: "Complaints" },
  { key: "inquiry", label: "Callbacks / Qs" },
  { key: "completed", label: "Completed" },
  { key: "missed", label: "Missed" },
  { key: "failed", label: "Failed" },
];

const PURPOSE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "morning_order_call", label: "Daily Morning Distributor Order Call (Priya)" },
  { value: "order_confirmation", label: "Order & Dispatch Confirmation" },
  { value: "callback_followup", label: "Busy / Requested Callback Follow-up" },
  { value: "custom_bakery_update", label: "Out-of-List / Custom Item Update" },
  { value: "wholesale_followup", label: "Wholesale / New Territory Follow-up" },
  { value: "general_followup", label: "General Distributor Follow-up" },
];

export const CallsPage: React.FC<Props> = ({
  selectedCallId,
  onSelectCall,
  outboundDraft,
  onClearOutboundDraft,
  status,
}) => {
  const [calls, setCalls] = useState<CallSession[]>([]);
  const [directionFilter, setDirectionFilter] = useState<"all" | "inbound" | "outbound">("all");
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<{
    call: CallSession;
    transcripts: TranscriptTurn[];
    enquiries: CustomerEnquiry[];
  } | null>(null);
  const [dialerOpen, setDialerOpen] = useState(false);
  const [dialForm, setDialForm] = useState<OutboundCallDraft>({
    to_number: "",
    customer_name: "",
    distributor_city: "",
    call_purpose: "morning_order_call",
    context_note: "",
    opening_line: "",
  });
  const [dialSubmitting, setDialSubmitting] = useState(false);
  const [dialFeedback, setDialFeedback] = useState<string | null>(null);
  const [dialError, setDialError] = useState<string | null>(null);
  const [autoFollowLive, setAutoFollowLive] = useState(true);
  const [livePartials, setLivePartials] = useState<{ caller: string; assistant: string }>({
    caller: "",
    assistant: "",
  });
  const [liveElapsedSec, setLiveElapsedSec] = useState(0);

  const selectedCallIdRef = useRef<number | null>(selectedCallId);
  const autoFollowRef = useRef<boolean>(autoFollowLive);
  const timelineBoxRef = useRef<HTMLDivElement | null>(null);
  selectedCallIdRef.current = selectedCallId;
  autoFollowRef.current = autoFollowLive;

  const loadCalls = async () => {
    const q = new URLSearchParams();
    if (directionFilter !== "all") q.set("direction", directionFilter);
    if (filter !== "all") q.set("status", filter);
    if (search.trim()) q.set("search", search.trim());
    const data = await apiRequest<{ calls: CallSession[] }>(
      `/api/admin/calls?${q.toString()}`
    );
    setCalls(data.calls);
    if (!selectedCallId && data.calls.length > 0) {
      onSelectCall(data.calls[0].id);
    }
  };

  useEffect(() => {
    loadCalls().catch(() => { });
  }, [filter, directionFilter]);

  useEffect(() => {
    if (outboundDraft) {
      setDialForm({
        to_number: outboundDraft.to_number || "",
        customer_name: outboundDraft.customer_name || "",
        distributor_city: outboundDraft.distributor_city || "",
        distributor_id: outboundDraft.distributor_id ?? null,
        call_purpose: outboundDraft.call_purpose || "morning_order_call",
        context_note: outboundDraft.context_note || "",
        opening_line: outboundDraft.opening_line || "",
        related_enquiry_id: outboundDraft.related_enquiry_id ?? null,
        related_callback_id: outboundDraft.related_callback_id ?? null,
      });
      setDialError(null);
      setDialFeedback(null);
      setDialerOpen(true);
      onClearOutboundDraft?.();
    }
  }, [outboundDraft]);

  useEffect(() => {
    setLivePartials({ caller: "", assistant: "" });
    if (!selectedCallId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    apiRequest<{
      call: CallSession;
      transcripts: TranscriptTurn[];
      enquiries: CustomerEnquiry[];
    }>(`/api/admin/calls/${selectedCallId}`)
      .then((fetched) => {
        if (cancelled) return;
        setDetail((prev) => {
          if (!prev || prev.call.id !== fetched.call.id) return fetched;
          const fetchedIds = new Set(fetched.transcripts.map((t) => t.id));
          const extraWsTurns = prev.transcripts.filter((t) => !fetchedIds.has(t.id));
          return extraWsTurns.length
            ? { ...fetched, transcripts: [...fetched.transcripts, ...extraWsTurns] }
            : fetched;
        });
      })
      .catch(() => { });
    return () => {
      cancelled = true;
    };
  }, [selectedCallId]);

  // Real-time WebSocket stream listener for zero-delay transcripts and call status updates
  useEffect(() => {
    const onLiveEvent = (rawEvt: Event) => {
      const evt = (rawEvt as CustomEvent<{ type: string; data: any }>).detail;
      if (!evt || !evt.type) return;
      const data = evt.data || {};
      const eventCallId = typeof data.call_session_id === "number" ? data.call_session_id : null;

      if (evt.type === "call_ringing") {
        if (data.call && data.call.id) {
          setCalls((prev) => {
            const exists = prev.some((c) => c.id === data.call.id);
            return exists
              ? prev.map((c) => (c.id === data.call.id ? { ...c, ...data.call } : c))
              : [data.call, ...prev];
          });
        } else {
          loadCalls().catch(() => { });
        }
        if (autoFollowRef.current && eventCallId) {
          onSelectCall(eventCallId);
        }
        return;
      }

      if (evt.type === "call_started") {
        const nextStatus = data.status || "in_progress";
        if (eventCallId) {
          setCalls((prev) => {
            const exists = prev.some((c) => c.id === eventCallId);
            if (!exists) {
              loadCalls().catch(() => { });
              return prev;
            }
            return prev.map((c) => (c.id === eventCallId ? { ...c, status: nextStatus } : c));
          });
          setDetail((prev) =>
            prev && prev.call.id === eventCallId
              ? { ...prev, call: { ...prev.call, status: nextStatus } }
              : prev
          );
          if (autoFollowRef.current && selectedCallIdRef.current !== eventCallId) {
            onSelectCall(eventCallId);
          }
        } else {
          loadCalls().catch(() => { });
        }
        return;
      }

      if (evt.type === "transcript_delta") {
        if (!eventCallId || eventCallId !== selectedCallIdRef.current) return;
        const speaker = data.speaker;
        const text = String(data.text || "");
        if (!text) return;
        if (speaker === "caller" || speaker === "assistant") {
          setLivePartials((prev) => ({ ...prev, [speaker]: text }));
        }
        return;
      }

      if (evt.type === "transcript_turn") {
        if (!eventCallId) return;
        if (data.speaker === "tool") {
          setCalls((prev) =>
            prev.map((c) =>
              c.id === eventCallId ? { ...c, tool_calls_count: (c.tool_calls_count || 0) + 1 } : c
            )
          );
        }
        if (eventCallId !== selectedCallIdRef.current) return;
        const newTurn: TranscriptTurn = {
          id: Number(data.id || Date.now()),
          speaker: data.speaker,
          text: String(data.text || ""),
          tool_name: data.tool_name || null,
          tool_payload: data.tool_payload || null,
          timestamp: data.timestamp || new Date().toISOString(),
        };
        if (data.speaker === "caller" || data.speaker === "assistant") {
          setLivePartials((prev) => ({ ...prev, [data.speaker]: "" }));
        }
        setDetail((prev) => {
          if (!prev || prev.call.id !== eventCallId) return prev;
          const dup = data.id && prev.transcripts.some((t) => t.id === Number(data.id));
          if (dup) return prev;
          return {
            ...prev,
            call:
              data.speaker === "tool"
                ? { ...prev.call, tool_calls_count: (prev.call.tool_calls_count || 0) + 1 }
                : prev.call,
            transcripts: [...prev.transcripts, newTurn],
          };
        });
        return;
      }

      if (evt.type === "call_ended" && eventCallId) {
        if (eventCallId === selectedCallIdRef.current) {
          setLivePartials({ caller: "", assistant: "" });
          apiRequest<{
            call: CallSession;
            transcripts: TranscriptTurn[];
            enquiries: CustomerEnquiry[];
          }>(`/api/admin/calls/${eventCallId}`)
            .then(setDetail)
            .catch(() => { });
        }
        loadCalls().catch(() => { });
      }
    };

    window.addEventListener("sd-live-event", onLiveEvent);
    return () => window.removeEventListener("sd-live-event", onLiveEvent);
  }, [onSelectCall]);

  // Live call duration tick & auto-scroll transcript viewport while active
  const activeCallStatus = detail?.call?.status || "";
  const isSelectedCallLive =
    activeCallStatus === "initiating" ||
    activeCallStatus === "ringing" ||
    activeCallStatus === "in_progress";

  useEffect(() => {
    if (!isSelectedCallLive || !detail?.call) {
      setLiveElapsedSec(detail?.call?.duration_seconds || 0);
      return;
    }
    const anchor = detail.call.answered_at || detail.call.started_at;
    const updateTick = () => {
      if (!anchor) return;
      const diff = Math.max(0, Math.floor((Date.now() - new Date(anchor).getTime()) / 1000));
      setLiveElapsedSec(diff);
    };
    updateTick();
    const id = window.setInterval(updateTick, 1000);
    return () => window.clearInterval(id);
  }, [isSelectedCallLive, detail?.call?.id, detail?.call?.answered_at, detail?.call?.started_at, detail?.call?.duration_seconds]);

  useEffect(() => {
    if (!timelineBoxRef.current) return;
    if (isSelectedCallLive || livePartials.caller || livePartials.assistant) {
      timelineBoxRef.current.scrollTop = timelineBoxRef.current.scrollHeight;
    }
  }, [detail?.transcripts.length, livePartials.caller, livePartials.assistant, isSelectedCallLive]);

  const placeOutboundCall = async (e: React.FormEvent) => {
    e.preventDefault();
    setDialSubmitting(true);
    setDialError(null);
    setDialFeedback(null);
    try {
      const res = await apiRequest<{
        initiated: boolean;
        call: CallSession;
        plivo_request_uuid: string | null;
      }>("/api/admin/calls/outbound", {
        method: "POST",
        body: JSON.stringify(dialForm),
      });
      setDialerOpen(false);
      setDialFeedback(
        `Outgoing AI call initiated to ${res.call.customer_phone || res.call.called_number} (${res.call.status}).`
      );
      setCalls((prev) =>
        prev.some((c) => c.id === res.call.id) ? prev : [res.call, ...prev]
      );
      setDetail({ call: res.call, transcripts: [], enquiries: [] });
      setLivePartials({ caller: "", assistant: "" });
      onSelectCall(res.call.id);
      loadCalls().catch(() => { });
    } catch (err) {
      setDialError(err instanceof Error ? err.message : "Failed to initiate outgoing call");
    } finally {
      setDialSubmitting(false);
    }
  };

  const hangupCall = async (callId: number) => {
    await apiRequest(`/api/admin/calls/${callId}/hangup`, { method: "POST" });
    await loadCalls();
    if (selectedCallId === callId) {
      const updated = await apiRequest<{
        call: CallSession;
        transcripts: TranscriptTurn[];
        enquiries: CustomerEnquiry[];
      }>(`/api/admin/calls/${callId}`);
      setDetail(updated);
    }
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Incoming & Outgoing Calls & Transcripts</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Incoming customer care & bakery orders plus outgoing AI follow-up & confirmation calls
          </p>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              loadCalls().catch(() => { });
            }}
            style={{ display: "flex", gap: 8 }}
          >
            <input
              className="input"
              placeholder="Search phone, name or summary..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ width: 220 }}
            />
            <button className="btn" type="submit">
              <Search size={15} /> Search
            </button>
          </form>
          <button
            type="button"
            className={`btn ${autoFollowLive ? "btn-primary" : ""}`}
            onClick={() => setAutoFollowLive((v) => !v)}
            title="Nayi call dial ya receive hote hi live transcript panel auto-open karein"
          >
            <Radio size={15} /> {autoFollowLive ? "Live Auto-Follow: ON" : "Live Auto-Follow: OFF"}
          </button>
          <button
            className="btn btn-primary"
            onClick={() => {
              setDialForm({
                to_number: "",
                customer_name: "",
                distributor_city: "",
                call_purpose: "morning_order_call",
                context_note: "",
                opening_line: "",
              });
              setDialError(null);
              setDialerOpen(true);
            }}
          >
            <PhoneOutgoing size={15} /> Make Outgoing Call
          </button>
        </div>
      </div>

      {dialFeedback && (
        <div className="badge badge-success" style={{ marginBottom: 14, padding: "10px 14px", borderRadius: 8 }}>
          {dialFeedback}
        </div>
      )}

      {status && (
        <div
          className="card card-pad"
          style={{
            marginBottom: 14,
            background: status.plivo.compliance.outbound_ready ? "#f0fdf4" : "#fffbeb",
            border: status.plivo.compliance.outbound_ready ? "1px solid #bbf7d0" : "1px solid #fde68a",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div style={{ display: "grid", gap: 4 }}>
            <div style={{ fontWeight: 700, fontSize: 13.5, color: status.plivo.compliance.outbound_ready ? "#166534" : "#92400e" }}>
              {status.plivo.compliance.outbound_ready
                ? "Live Plivo Calling Ready (₹0 Free Brain + Plivo Speech STT + Free TTS)"
                : "Live Plivo Calling Setup Incomplete — Neeche check karein:"}
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 10, fontSize: 12, color: "#334155" }}>
              <span>
                {status.plivo.compliance.plivo_credentials_set ? "✅" : "❌"} Plivo Auth ID/Token
              </span>
              <span>
                {status.plivo.compliance.plivo_number_configured ? "✅" : "❌"} Plivo Number ({status.plivo.compliance.plivo_number || "Not set"})
              </span>
              <span>
                {status.plivo.compliance.https_webhook_url_ready ? "✅" : "❌"} HTTPS URL ({status.plivo.compliance.public_base_url})
              </span>
              <span>
                ✅ Free Brain ({status.free_voice?.groq_ready ? "Groq Ready" : "Built-in Ready"})
              </span>
            </div>
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                const url = `${status.plivo.compliance.public_base_url || window.location.origin}/api/plivo/answer`;
                navigator.clipboard.writeText(url).catch(() => { });
                setDialFeedback(`Copied Plivo Answer URL: ${url}`);
              }}
            >
              <Copy size={13} /> Copy Answer URL
            </button>
          </div>
        </div>
      )}

      <div style={{ display: "flex", gap: 8, marginBottom: 10, flexWrap: "wrap", alignItems: "center" }}>
        <span style={{ fontSize: 12, fontWeight: 700, color: "var(--text-muted)" }}>DIRECTION:</span>
        {(["all", "inbound", "outbound"] as const).map((dir) => (
          <button
            key={dir}
            className={`btn btn-sm ${directionFilter === dir ? "btn-primary" : ""}`}
            onClick={() => setDirectionFilter(dir)}
          >
            {dir === "all" ? "All Directions" : dir === "inbound" ? "Incoming" : "Outgoing"}
          </button>
        ))}
      </div>

      <div style={{ display: "flex", gap: 8, marginBottom: 16, flexWrap: "wrap" }}>
        {CALL_FILTERS.map((f) => (
          <button
            key={f.key}
            className={`btn btn-sm ${filter === f.key ? "btn-primary" : ""}`}
            onClick={() => setFilter(f.key)}
          >
            {f.label}
          </button>
        ))}
      </div>

      <div className="split-grid" style={{ gridTemplateColumns: "1fr 1.25fr", alignItems: "start" }}>
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Customer / Direction</th>
                  <th>Category</th>
                  <th>Dur.</th>
                  <th>Tools</th>
                </tr>
              </thead>
              <tbody>
                {calls.length ? (
                  calls.map((c) => (
                    <tr
                      key={c.id}
                      className="clickable"
                      onClick={() => onSelectCall(c.id)}
                      style={{
                        background: c.id === selectedCallId ? "#f0fdfa" : undefined,
                      }}
                    >
                      <td>
                        <div style={{ fontWeight: 600 }}>
                          {c.customer_phone || c.caller_number}
                          {c.customer_name ? ` · ${c.customer_name}` : ""}
                        </div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)", display: "flex", gap: 6, alignItems: "center", marginTop: 2 }}>
                          <span className={statusBadge(c.direction)} style={{ padding: "1px 6px" }}>
                            {c.direction === "outbound" ? "Outgoing" : "Incoming"}
                          </span>
                          <span>{c.started_at ? new Date(c.started_at).toLocaleString() : ""}</span>
                        </div>
                      </td>
                      <td>
                        <span className={statusBadge(c.call_classification || c.status)}>
                          {c.call_classification || c.status}
                        </span>
                      </td>
                      <td className="tabular">{c.duration_seconds}s</td>
                      <td className="tabular">{c.tool_calls_count}</td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={4} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                      No calls match this filter.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card card-pad">
          {detail ? (
            <div>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, marginBottom: 14 }}>
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <Phone size={16} color="#0f766e" />
                    <strong style={{ fontSize: 17 }}>
                      {detail.call.customer_phone || detail.call.caller_number}
                      {detail.call.customer_name ? ` (${detail.call.customer_name})` : ""}
                    </strong>
                    <span className={statusBadge(detail.call.direction)}>
                      {detail.call.direction === "outbound" ? "Outgoing" : "Incoming"}
                    </span>
                    <span className={statusBadge(detail.call.status)}>{detail.call.status}</span>
                    {detail.call.call_classification && (
                      <span className={statusBadge(detail.call.call_classification)}>
                        {detail.call.call_classification}
                      </span>
                    )}
                    {detail.call.ended_by_ai && (
                      <span className="badge badge-info">Auto Closed</span>
                    )}
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 4 }}>
                    UUID: <code>{detail.call.call_uuid}</code> · Language: {detail.call.detected_language}
                    {detail.call.distributor_city ? ` · City: ${detail.call.distributor_city}` : ""}
                    {detail.call.call_outcome_status ? ` · Outcome: ${detail.call.call_outcome_status}` : ""}
                  </div>
                  {detail.call.outbound_context && (
                    <div style={{ fontSize: 12.5, color: "var(--brand-teal)", marginTop: 4 }}>
                      <strong>Outbound Purpose ({detail.call.outbound_purpose}):</strong> {detail.call.outbound_context}
                    </div>
                  )}
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  {["initiating", "ringing", "in_progress"].includes(detail.call.status) && (
                    <button
                      className="btn btn-sm btn-danger"
                      onClick={() => hangupCall(detail.call.id).catch(() => { })}
                    >
                      <PhoneOff size={13} /> End Call
                    </button>
                  )}
                  <div className="tabular" style={{ fontSize: 13, color: "var(--text-secondary)", fontWeight: 600 }}>
                    {detail.call.duration_seconds}s
                  </div>
                </div>
              </div>

              {detail.call.report_json && (
                <div
                  style={{
                    background: "#f0fdfa",
                    border: "1px solid #99f6e4",
                    borderRadius: 10,
                    padding: 12,
                    marginBottom: 16,
                    fontSize: 13,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                    <span style={{ fontSize: 11.5, fontWeight: 700, color: "#0f766e" }}>
                      OWNER POST-CALL JSON REPORT ({detail.call.report_json.date})
                    </span>
                    <button
                      className="btn btn-sm"
                      onClick={() =>
                        navigator.clipboard
                          .writeText(JSON.stringify(detail.call.report_json, null, 2))
                          .catch(() => { })
                      }
                    >
                      <Copy size={12} /> Copy JSON
                    </button>
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 8 }}>
                    <span className={statusBadge(detail.call.report_json.call_status)}>
                      call_status: {detail.call.report_json.call_status}
                    </span>
                    <span className={detail.call.report_json.order_received ? "badge badge-success" : "badge badge-muted"}>
                      order_received: {detail.call.report_json.order_received ? "true" : "false"}
                    </span>
                    {detail.call.report_json.callback_time && (
                      <span className="badge badge-warning">callback: {detail.call.report_json.callback_time}</span>
                    )}
                    {detail.call.report_json.complaint && (
                      <span className="badge badge-danger">complaint: {detail.call.report_json.complaint}</span>
                    )}
                    {detail.call.report_json.questions_to_answer && (
                      <span className="badge badge-warning">Q&amp;A: {detail.call.report_json.questions_to_answer}</span>
                    )}
                  </div>
                  {detail.call.report_json.order_items.length > 0 && (
                    <div style={{ marginBottom: 8, fontSize: 12.5 }}>
                      {detail.call.report_json.order_items.map((it, idx) => (
                        <div key={idx} style={{ padding: "2px 0" }}>
                          <strong>{it.product}</strong> — {it.quantity} {it.unit}
                          {it.delivery_by ? ` (Delivery: ${it.delivery_by})` : ""}
                          {it.notes ? ` · ${it.notes}` : ""}
                        </div>
                      ))}
                    </div>
                  )}
                  <details>
                    <summary style={{ cursor: "pointer", fontSize: 12, fontWeight: 600 }}>
                      View exact JSON payload
                    </summary>
                    <pre style={{ fontSize: 11.5, whiteSpace: "pre-wrap", margin: "6px 0 0" }}>
                      {JSON.stringify(detail.call.report_json, null, 2)}
                    </pre>
                  </details>
                </div>
              )}

              {detail.call.ai_summary && (
                <div
                  style={{
                    background: "#f8fafc",
                    border: "1px solid var(--border)",
                    borderRadius: 10,
                    padding: 12,
                    marginBottom: 16,
                    fontSize: 13.5,
                  }}
                >
                  <div style={{ fontSize: 11.5, fontWeight: 700, color: "var(--text-muted)", marginBottom: 4 }}>
                    AI CALL SUMMARY
                  </div>
                  {detail.call.ai_summary}
                </div>
              )}

              {detail.call.transfer_status && (
                <div className="badge badge-info" style={{ marginBottom: 14 }}>
                  Transfer status: {detail.call.transfer_status}{" "}
                  {detail.call.transfer_target ? `→ ${detail.call.transfer_target}` : ""}
                </div>
              )}

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
                <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text-muted)", display: "flex", alignItems: "center", gap: 8 }}>
                  <span>CONVERSATION & TOOL CALL TIMELINE ({detail.transcripts.length})</span>
                  {isSelectedCallLive && (
                    <span className="badge badge-danger" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                      <span className="live-dot" />
                      LIVE · {liveElapsedSec}s
                    </span>
                  )}
                </div>
                {isSelectedCallLive && (
                  <span style={{ fontSize: 12, color: "var(--brand-teal)", fontWeight: 600 }}>
                    Real-time transcript streaming active
                  </span>
                )}
              </div>

              <div ref={timelineBoxRef} style={{ maxHeight: 480, overflowY: "auto" }}>
                {detail.transcripts.length || livePartials.caller || livePartials.assistant ? (
                  <>
                    {detail.transcripts.map((t) => (
                      <div
                        key={t.id}
                        className={`transcript-bubble ${t.speaker === "caller"
                          ? "transcript-caller"
                          : t.speaker === "assistant"
                            ? "transcript-assistant"
                            : "transcript-tool"
                          }`}
                      >
                        <div style={{ fontWeight: 700, fontSize: 11.5, marginBottom: 3, textTransform: "uppercase" }}>
                          {t.speaker === "tool" ? (
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <Wrench size={12} /> Tool: {t.tool_name}
                            </span>
                          ) : (
                            t.speaker
                          )}
                        </div>
                        <div>{t.text}</div>
                        {t.tool_payload && (
                          <details style={{ marginTop: 6 }}>
                            <summary style={{ cursor: "pointer", fontSize: 12 }}>
                              View catalog query & tool result
                            </summary>
                            <pre style={{ fontSize: 11.5, whiteSpace: "pre-wrap", margin: "6px 0 0" }}>
                              {JSON.stringify(t.tool_payload, null, 2)}
                            </pre>
                          </details>
                        )}
                      </div>
                    ))}
                    {livePartials.caller && (
                      <div className="transcript-bubble transcript-caller transcript-live">
                        <div style={{ fontWeight: 700, fontSize: 11.5, marginBottom: 3, textTransform: "uppercase", display: "flex", alignItems: "center", gap: 6 }}>
                          <span className="live-dot" /> CALLER (SPEAKING LIVE...)
                        </div>
                        <div>{livePartials.caller}</div>
                      </div>
                    )}
                    {livePartials.assistant && (
                      <div className="transcript-bubble transcript-assistant transcript-live">
                        <div style={{ fontWeight: 700, fontSize: 11.5, marginBottom: 3, textTransform: "uppercase", display: "flex", alignItems: "center", gap: 6 }}>
                          <span className="live-dot" /> ASSISTANT (SPEAKING LIVE...)
                        </div>
                        <div>{livePartials.assistant}</div>
                      </div>
                    )}
                  </>
                ) : (
                  <div style={{ color: "var(--text-muted)", fontSize: 13.5, padding: 16 }}>
                    {isSelectedCallLive
                      ? detail.call.status === "ringing" || detail.call.status === "initiating"
                        ? "Phone ring ho raha hai... Call pick hote hi live transcript yahan turant chalenge."
                        : "Call connected — aawaz aate hi live transcript yahan turant dikhne lagenge."
                      : "No transcript turns recorded for this call."}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <div style={{ color: "var(--text-muted)", textAlign: "center", padding: 36 }}>
              Select a call on the left to inspect its transcript, tool lookups, and AI summary.
            </div>
          )}
        </div>
      </div>

      {dialerOpen && (
        <div className="modal-backdrop">
          <div className="modal-card card-pad">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <PhoneOutgoing size={18} color="#0f766e" />
                <h3 style={{ margin: 0 }}>Start Outgoing AI Call (Plivo + Gemini Live)</h3>
              </div>
              <button className="btn btn-sm" onClick={() => setDialerOpen(false)}>
                <X size={15} />
              </button>
            </div>

            {status && !status.plivo.compliance.outbound_ready && (
              <div className="badge badge-warning" style={{ marginBottom: 12, display: "block", padding: "10px 12px", borderRadius: 8 }}>
                Live PSTN outgoing check: ensure <code>PLIVO_AUTH_ID</code>, <code>PLIVO_AUTH_TOKEN</code>, approved <code>PLIVO_PHONE_NUMBER</code>, <code>GEMINI_API_KEY</code>, and a public HTTPS <code>PUBLIC_BASE_URL</code> are configured in backend env.
              </div>
            )}

            <form onSubmit={placeOutboundCall} style={{ display: "grid", gap: 12 }}>
              <div className="split-grid">
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Distributor / Customer Mobile Number</label>
                  <input
                    className="input"
                    placeholder="+9198XXXXXXXX or 10-digit"
                    value={dialForm.to_number}
                    onChange={(e) => setDialForm({ ...dialForm, to_number: e.target.value })}
                    required
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12.5, fontWeight: 600 }}>Distributor Name</label>
                  <input
                    className="input"
                    placeholder="e.g. Sharma Traders"
                    value={dialForm.customer_name}
                    onChange={(e) => setDialForm({ ...dialForm, customer_name: e.target.value })}
                  />
                </div>
              </div>

              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>City / Area ({"{{distributor_city}}"})</label>
                <input
                  className="input"
                  placeholder="e.g. Kanpur / Kidwai Nagar"
                  value={dialForm.distributor_city || ""}
                  onChange={(e) => setDialForm({ ...dialForm, distributor_city: e.target.value })}
                />
              </div>

              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>Outgoing Call Purpose</label>
                <select
                  className="select"
                  value={dialForm.call_purpose}
                  onChange={(e) => setDialForm({ ...dialForm, call_purpose: e.target.value })}
                >
                  {PURPOSE_OPTIONS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>
                  What AI Should Discuss / Context (Hindi / Hinglish / English)
                </label>
                <textarea
                  className="textarea"
                  rows={3}
                  placeholder="e.g. Confirm delivery for 1 kg Eggless Chocolate Truffle Cake tomorrow 6 PM, or ask for custom cake flavor preference & budget."
                  value={dialForm.context_note}
                  onChange={(e) => setDialForm({ ...dialForm, context_note: e.target.value })}
                />
              </div>

              <div>
                <label style={{ fontSize: 12.5, fontWeight: 600 }}>
                  Custom First Sentence (Optional — auto-generated if empty)
                </label>
                <input
                  className="input"
                  placeholder="Namaste! Main SDZ Foods Products se bol rahi hoon..."
                  value={dialForm.opening_line || ""}
                  onChange={(e) => setDialForm({ ...dialForm, opening_line: e.target.value })}
                />
              </div>

              {dialError && (
                <div className="badge badge-danger" style={{ padding: "8px 12px", borderRadius: 8 }}>
                  {dialError}
                </div>
              )}

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button type="button" className="btn" onClick={() => setDialerOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={dialSubmitting}>
                  <PhoneOutgoing size={14} /> {dialSubmitting ? "Dialing via Plivo..." : "Dial Customer Now"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
