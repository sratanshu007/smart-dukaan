import React, { useEffect, useState } from "react";
import { Phone, Search, Wrench } from "lucide-react";
import { apiRequest } from "../api/client";
import type { CallSession, CustomerEnquiry, TranscriptTurn } from "../types";
import { statusBadge } from "./OverviewPage";

interface Props {
  selectedCallId: number | null;
  onSelectCall: (id: number | null) => void;
}

const CALL_FILTERS: Array<{ key: string; label: string }> = [
  { key: "all", label: "All Calls" },
  { key: "active", label: "Active" },
  { key: "genuine_lead", label: "Genuine Leads" },
  { key: "owner_message", label: "Owner Messages" },
  { key: "spam_filtered", label: "Spam / IVR / Timepass" },
  { key: "completed", label: "Completed" },
  { key: "missed", label: "Missed" },
  { key: "failed", label: "Failed" },
];

export const CallsPage: React.FC<Props> = ({ selectedCallId, onSelectCall }) => {
  const [calls, setCalls] = useState<CallSession[]>([]);
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<{
    call: CallSession;
    transcripts: TranscriptTurn[];
    enquiries: CustomerEnquiry[];
  } | null>(null);

  const loadCalls = async () => {
    const q = new URLSearchParams();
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
    loadCalls().catch(() => {});
  }, [filter]);

  useEffect(() => {
    if (!selectedCallId) {
      setDetail(null);
      return;
    }
    apiRequest<{
      call: CallSession;
      transcripts: TranscriptTurn[];
      enquiries: CustomerEnquiry[];
    }>(`/api/admin/calls/${selectedCallId}`)
      .then(setDetail)
      .catch(() => {});
  }, [selectedCallId]);

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Calls, Classification & Transcripts</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Inspect business inquiries, owner messages, IVR/telemarketing terminations, AI summaries, and tool executions
          </p>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            loadCalls().catch(() => {});
          }}
          style={{ display: "flex", gap: 8 }}
        >
          <input
            className="input"
            placeholder="Search phone or summary..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ width: 240 }}
          />
          <button className="btn" type="submit">
            <Search size={15} /> Search
          </button>
        </form>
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
                  <th>Caller</th>
                  <th>Classification</th>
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
                        <div style={{ fontWeight: 600 }}>{c.caller_number}</div>
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {c.started_at ? new Date(c.started_at).toLocaleString() : ""}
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
                    <strong style={{ fontSize: 17 }}>{detail.call.caller_number}</strong>
                    <span className={statusBadge(detail.call.status)}>{detail.call.status}</span>
                    {detail.call.call_classification && (
                      <span className={statusBadge(detail.call.call_classification)}>
                        {detail.call.call_classification}
                      </span>
                    )}
                    {detail.call.ended_by_ai && (
                      <span className="badge badge-info">[END_CALL]</span>
                    )}
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 4 }}>
                    UUID: <code>{detail.call.call_uuid}</code> · Language: {detail.call.detected_language} · Model: {detail.call.gemini_model_used}
                  </div>
                  {detail.call.end_call_reason && (
                    <div style={{ fontSize: 12.5, color: "var(--text-secondary)", marginTop: 4 }}>
                      Termination Reason: {detail.call.end_call_reason}
                    </div>
                  )}
                </div>
                <div className="tabular" style={{ fontSize: 13, color: "var(--text-secondary)", fontWeight: 600 }}>
                  {detail.call.duration_seconds}s
                </div>
              </div>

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

              <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text-muted)", marginBottom: 10 }}>
                CONVERSATION & TOOL CALL TIMELINE ({detail.transcripts.length})
              </div>

              <div style={{ maxHeight: 480, overflowY: "auto" }}>
                {detail.transcripts.length ? (
                  detail.transcripts.map((t) => (
                    <div
                      key={t.id}
                      className={`transcript-bubble ${
                        t.speaker === "caller"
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
                            View tool arguments & result
                          </summary>
                          <pre style={{ fontSize: 11.5, whiteSpace: "pre-wrap", margin: "6px 0 0" }}>
                            {JSON.stringify(t.tool_payload, null, 2)}
                          </pre>
                        </details>
                      )}
                    </div>
                  ))
                ) : (
                  <div style={{ color: "var(--text-muted)", fontSize: 13.5, padding: 16 }}>
                    No transcript turns recorded for this call.
                  </div>
                )}
              </div>
            </div>
          ) : (
            <div style={{ color: "var(--text-muted)", textAlign: "center", padding: 36 }}>
              Select a call on the left to inspect its classification, transcript, and tool calls.
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
