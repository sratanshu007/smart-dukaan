import React, { useEffect, useRef, useState } from "react";
import {
  Edit3,
  FileText,
  Image as ImageIcon,
  MessageSquareText,
  PhoneCall,
  Plus,
  RefreshCw,
  Square,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { apiRequest } from "../api/client";
import type { DocumentCampaign, DocumentContact, SystemStatus } from "../types";
import { statusBadge } from "./OverviewPage";

interface Props {
  status?: SystemStatus | null;
  onOpenCall: (callId: number) => void;
}

export const DocumentsPage: React.FC<Props> = ({ status, onOpenCall }) => {
  const [campaigns, setCampaigns] = useState<DocumentCampaign[]>([]);
  const [selectedCampaignId, setSelectedCampaignId] = useState<number | null>(null);
  const [campaignDetail, setCampaignDetail] = useState<{
    campaign: DocumentCampaign;
    contacts: DocumentContact[];
  } | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadTopic, setUploadTopic] = useState("");
  const [uploading, setUploading] = useState(false);

  const [delaySeconds, setDelaySeconds] = useState(4);
  const [onlyPending, setOnlyPending] = useState(true);
  const [callingId, setCallingId] = useState<number | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);

  const [editingTopic, setEditingTopic] = useState("");
  const [editingTitle, setEditingTitle] = useState("");
  const [savingCampaign, setSavingCampaign] = useState(false);

  const [contactModalOpen, setContactModalOpen] = useState(false);
  const [editingContact, setEditingContact] = useState<DocumentContact | null>(null);
  const [contactForm, setContactForm] = useState({
    name: "",
    phone_number: "",
    city: "",
    topic_or_purpose: "",
    notes: "",
  });

  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const selectedCampaignIdRef = useRef<number | null>(selectedCampaignId);
  selectedCampaignIdRef.current = selectedCampaignId;

  const loadCampaigns = async (selectId?: number | null) => {
    const res = await apiRequest<{ campaigns: DocumentCampaign[] }>("/api/admin/documents");
    setCampaigns(res.campaigns);
    const targetId = selectId ?? selectedCampaignIdRef.current ?? res.campaigns[0]?.id ?? null;
    if (targetId && res.campaigns.some((c) => c.id === targetId)) {
      setSelectedCampaignId(targetId);
    } else if (res.campaigns.length > 0) {
      setSelectedCampaignId(res.campaigns[0].id);
    } else {
      setSelectedCampaignId(null);
      setCampaignDetail(null);
    }
  };

  const loadDetail = async (campaignId: number) => {
    const res = await apiRequest<{
      campaign: DocumentCampaign;
      contacts: DocumentContact[];
    }>(`/api/admin/documents/${campaignId}`);
    setCampaignDetail(res);
    setEditingTitle(res.campaign.title);
    setEditingTopic(res.campaign.call_topic);
  };

  useEffect(() => {
    loadCampaigns().catch(() => {});
  }, []);

  useEffect(() => {
    if (!selectedCampaignId) {
      setCampaignDetail(null);
      return;
    }
    loadDetail(selectedCampaignId).catch(() => {});
  }, [selectedCampaignId]);

  // Real-time WebSocket updates for document contact call statuses & post-call summaries
  useEffect(() => {
    const onLiveEvent = (rawEvt: Event) => {
      const evt = (rawEvt as CustomEvent<{ type: string; data: any }>).detail;
      if (!evt || !evt.type) return;
      const cid = selectedCampaignIdRef.current;
      if (!cid) return;

      if (evt.type === "document_contact_updated") {
        const d = evt.data || {};
        if (d.campaign_id !== cid) return;
        setCampaignDetail((prev) => {
          if (!prev || prev.campaign.id !== cid) return prev;
          const updatedContacts = prev.contacts.map((ct) =>
            ct.id === d.contact_id
              ? {
                  ...ct,
                  call_status: d.call_status || ct.call_status,
                  last_call_session_id: d.call_session_id ?? ct.last_call_session_id,
                  last_call_summary:
                    d.last_call_summary !== undefined ? d.last_call_summary : ct.last_call_summary,
                  last_call_outcome:
                    d.last_call_outcome !== undefined ? d.last_call_outcome : ct.last_call_outcome,
                  call_session: d.call_session_id
                    ? {
                        ...(ct.call_session || {
                          id: d.call_session_id,
                          status: d.call_status || "",
                          duration_seconds: d.duration_seconds || 0,
                          ai_summary: d.last_call_summary || "",
                          call_outcome_status: d.last_call_outcome || "",
                          call_classification: "",
                          report_json: d.report_json ?? null,
                          callback_time: "",
                          questions_to_answer: "",
                          error_message: "",
                          started_at: null,
                          ended_at: null,
                        }),
                        status: d.call_status || ct.call_status,
                        duration_seconds: d.duration_seconds ?? ct.call_session?.duration_seconds ?? 0,
                        ai_summary: d.last_call_summary ?? ct.call_session?.ai_summary ?? "",
                        call_outcome_status:
                          d.last_call_outcome ?? ct.call_session?.call_outcome_status ?? "",
                        report_json: d.report_json ?? ct.call_session?.report_json ?? null,
                      }
                    : ct.call_session,
                }
              : ct
          );
          return { ...prev, contacts: updatedContacts };
        });
        if (d.call_status === "completed" || d.call_status === "missed" || d.call_status === "failed") {
          loadCampaigns(cid).catch(() => {});
        }
        return;
      }

      if (evt.type === "call_ended") {
        loadDetail(cid).catch(() => {});
        loadCampaigns(cid).catch(() => {});
      }
    };

    window.addEventListener("sd-live-event", onLiveEvent);
    return () => window.removeEventListener("sd-live-event", onLiveEvent);
  }, []);

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) {
      setError("Kripya pehle koi Photo (JPG/PNG) ya PDF file select karein.");
      return;
    }
    setUploading(true);
    setError(null);
    setFeedback(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      if (uploadTitle.trim()) fd.append("title", uploadTitle.trim());
      if (uploadTopic.trim()) fd.append("call_topic", uploadTopic.trim());

      const res = await apiRequest<{
        campaign: DocumentCampaign;
        contacts: DocumentContact[];
        extraction_warning?: string;
      }>("/api/admin/documents/extract", {
        method: "POST",
        body: fd,
      });

      setCampaignDetail({ campaign: res.campaign, contacts: res.contacts });
      setEditingTitle(res.campaign.title);
      setEditingTopic(res.campaign.call_topic);
      setSelectedCampaignId(res.campaign.id);
      await loadCampaigns(res.campaign.id);
      setFile(null);
      setUploadTitle("");
      setUploadTopic("");
      if (fileInputRef.current) fileInputRef.current.value = "";
      setFeedback(
        res.contacts.length > 0
          ? `File read ho gayi! ${res.contacts.length} phone numbers aur unka data extract hua hai.`
          : res.extraction_warning || "File upload hui, par koi valid Indian mobile number nahi mila. Aap manual '+ Add Number' bhi kar sakte hain."
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Document upload failed");
    } finally {
      setUploading(false);
    }
  };

  const saveCampaignMeta = async () => {
    if (!campaignDetail) return;
    setSavingCampaign(true);
    setError(null);
    try {
      const res = await apiRequest<{
        campaign: DocumentCampaign;
        contacts: DocumentContact[];
      }>(`/api/admin/documents/${campaignDetail.campaign.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          title: editingTitle.trim() || campaignDetail.campaign.title,
          call_topic: editingTopic,
        }),
      });
      setCampaignDetail(res);
      await loadCampaigns(res.campaign.id);
      setFeedback("Campaign title aur call objective update ho gaya.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Update failed");
    } finally {
      setSavingCampaign(false);
    }
  };

  const deleteCampaign = async (id: number) => {
    if (!window.confirm("Kya aap is uploaded document campaign ko delete karna chahte hain?")) return;
    await apiRequest(`/api/admin/documents/${id}`, { method: "DELETE" });
    await loadCampaigns(null);
  };

  const toggleContactSelect = async (ct: DocumentContact) => {
    const nextVal = !ct.is_selected;
    setCampaignDetail((prev) =>
      prev
        ? {
            ...prev,
            contacts: prev.contacts.map((x) =>
              x.id === ct.id ? { ...x, is_selected: nextVal } : x
            ),
          }
        : prev
    );
    await apiRequest(`/api/admin/documents/contacts/${ct.id}`, {
      method: "PATCH",
      body: JSON.stringify({ is_selected: nextVal }),
    }).catch(() => {});
  };

  const openContactModal = (ct: DocumentContact | null) => {
    setEditingContact(ct);
    setContactForm({
      name: ct?.name || "",
      phone_number: ct?.phone_number || "",
      city: ct?.city || "",
      topic_or_purpose: ct?.topic_or_purpose || "",
      notes: ct?.notes || "",
    });
    setContactModalOpen(true);
  };

  const saveContact = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!campaignDetail) return;
    setError(null);
    try {
      if (editingContact) {
        await apiRequest(`/api/admin/documents/contacts/${editingContact.id}`, {
          method: "PATCH",
          body: JSON.stringify(contactForm),
        });
      } else {
        await apiRequest(`/api/admin/documents/${campaignDetail.campaign.id}/contacts`, {
          method: "POST",
          body: JSON.stringify(contactForm),
        });
      }
      setContactModalOpen(false);
      await loadDetail(campaignDetail.campaign.id);
      await loadCampaigns(campaignDetail.campaign.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save contact");
    }
  };

  const removeContact = async (contactId: number) => {
    if (!campaignDetail) return;
    await apiRequest(`/api/admin/documents/contacts/${contactId}`, { method: "DELETE" });
    await loadDetail(campaignDetail.campaign.id);
    await loadCampaigns(campaignDetail.campaign.id);
  };

  const callSingle = async (ct: DocumentContact) => {
    setCallingId(ct.id);
    setError(null);
    setFeedback(null);
    try {
      const res = await apiRequest<{
        initiated: boolean;
        call: { id: number; status: string };
      }>(`/api/admin/documents/contacts/${ct.id}/call`, { method: "POST" });
      setFeedback(
        `AI Call lag gayi: ${ct.name || ct.phone_number} (${ct.phone_number}) — live transcript dekhne ke liye 'Transcript' button dabayein.`
      );
      if (campaignDetail) {
        await loadDetail(campaignDetail.campaign.id);
      }
      if (res.call?.id) {
        // Keep user here or let them click Transcript; updating contact immediately
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to initiate call");
    } finally {
      setCallingId(null);
    }
  };

  const startCallAll = async () => {
    if (!campaignDetail) return;
    setBatchBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const selectedIds = campaignDetail.contacts
        .filter((c) => c.is_selected && (!onlyPending || ["pending", "failed", "missed"].includes(c.call_status)))
        .map((c) => c.id);
      if (selectedIds.length === 0) {
        setError("Call karne ke liye koi selected/pending number nahi bacha.");
        return;
      }
      const res = await apiRequest<{
        mode: string;
        queued_count?: number;
        initiated_count?: number;
        total_attempted: number;
      }>(`/api/admin/documents/${campaignDetail.campaign.id}/call-all`, {
        method: "POST",
        body: JSON.stringify({
          contact_ids: selectedIds,
          delay_seconds: delaySeconds,
          only_pending: onlyPending,
          background: true,
        }),
      });
      setFeedback(
        res.mode === "background"
          ? `${res.queued_count} numbers calling queue mein lag gaye hain (har ${delaySeconds}s ke gap par call hogi). Status aur summary yahan live update honge.`
          : `${res.initiated_count}/${res.total_attempted} calls initiate ho gayi hain.`
      );
      await loadDetail(campaignDetail.campaign.id);
      await loadCampaigns(campaignDetail.campaign.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Batch calling failed");
    } finally {
      setBatchBusy(false);
    }
  };

  const stopQueue = async () => {
    if (!campaignDetail) return;
    setBatchBusy(true);
    try {
      await apiRequest(`/api/admin/documents/${campaignDetail.campaign.id}/stop-calls`, {
        method: "POST",
      });
      setFeedback("Remaining queued calls rok di gayi hain.");
      await loadDetail(campaignDetail.campaign.id);
      await loadCampaigns(campaignDetail.campaign.id);
    } finally {
      setBatchBusy(false);
    }
  };

  const activeCamp = campaignDetail?.campaign ?? null;
  const contacts = campaignDetail?.contacts ?? [];
  const selectedCallCount = contacts.filter(
    (c) => c.is_selected && (!onlyPending || ["pending", "failed", "missed"].includes(c.call_status))
  ).length;

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18, flexWrap: "wrap", gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 22 }}>Photo / PDF Contact Extractor & AI Dialer</h2>
          <p style={{ margin: "4px 0 0", fontSize: 13.5, color: "var(--text-muted)" }}>
            Photo (diary, visiting card, screenshot) ya PDF upload karein — AI saare numbers aur unka data nikal kar sabko call karega aur kis baat ki uska poora summary dikhayega
          </p>
        </div>
      </div>

      {status && !status.gemini.configured && (
        <div className="badge badge-warning" style={{ marginBottom: 14, display: "block", padding: "10px 14px", borderRadius: 8 }}>
          Image/scanned PDF reading ke liye Render par <code>GEMINI_API_KEY</code> zaroori hai (plain TXT/CSV fallback bina key ke bhi kaam karta hai).
        </div>
      )}

      {status && !status.plivo.compliance.outbound_ready && (
        <div className="badge badge-warning" style={{ marginBottom: 14, display: "block", padding: "10px 14px", borderRadius: 8 }}>
          Live calling ke liye <code>PLIVO_AUTH_ID</code>, <code>PLIVO_AUTH_TOKEN</code>, <code>PLIVO_PHONE_NUMBER</code> aur <code>https:// PUBLIC_BASE_URL</code> set hona chahiye.
        </div>
      )}

      {feedback && (
        <div className="badge badge-success" style={{ marginBottom: 14, display: "block", padding: "10px 14px", borderRadius: 8 }}>
          {feedback}
        </div>
      )}
      {error && (
        <div className="badge badge-danger" style={{ marginBottom: 14, display: "block", padding: "10px 14px", borderRadius: 8 }}>
          {error}
        </div>
      )}

      {/* Upload Photo / PDF Card */}
      <div className="card card-pad" style={{ marginBottom: 18 }}>
        <form onSubmit={handleUpload} style={{ display: "grid", gap: 12 }}>
          <div style={{ display: "grid", gridTemplateColumns: "1.4fr 1fr 1.3fr auto", gap: 12, alignItems: "end" }}>
            <div>
              <label style={{ display: "block", fontSize: 12.5, fontWeight: 600, marginBottom: 5 }}>
                1. Select Photo or PDF (JPG, PNG, WebP, PDF, CSV/TXT)
              </label>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.jpg,.jpeg,.png,.webp,.heic,.txt,.csv,image/*,application/pdf"
                className="input"
                onChange={(e) => {
                  const f = e.target.files?.[0] || null;
                  setFile(f);
                  if (f && !uploadTitle) {
                    setUploadTitle(f.name.replace(/\.[^.]+$/, ""));
                  }
                }}
              />
            </div>
            <div>
              <label style={{ display: "block", fontSize: 12.5, fontWeight: 600, marginBottom: 5 }}>
                2. List / Campaign Name (optional)
              </label>
              <input
                className="input"
                value={uploadTitle}
                onChange={(e) => setUploadTitle(e.target.value)}
                placeholder="e.g. Pending Payment List Dec"
              />
            </div>
            <div>
              <label style={{ display: "block", fontSize: 12.5, fontWeight: 600, marginBottom: 5 }}>
                3. Kis Baat Ke Liye Call Hai? (Optional hint)
              </label>
              <input
                className="input"
                value={uploadTopic}
                onChange={(e) => setUploadTopic(e.target.value)}
                placeholder="e.g. Pending payment / Order confirm / Inquiry"
              />
            </div>
            <button type="submit" className="btn btn-primary" disabled={uploading || !file}>
              <Upload size={15} /> {uploading ? "Reading File..." : "Extract Numbers"}
            </button>
          </div>
          {file && (
            <div style={{ fontSize: 12.5, color: "var(--brand-teal)", display: "flex", alignItems: "center", gap: 6 }}>
              {file.type.startsWith("image/") ? <ImageIcon size={14} /> : <FileText size={14} />}
              <span>
                Selected: <strong>{file.name}</strong> ({Math.max(1, Math.round(file.size / 1024))} KB)
              </span>
            </div>
          )}
        </form>
      </div>

      {/* Saved Uploaded Campaigns Tabs */}
      {campaigns.length > 0 && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 16 }}>
          {campaigns.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`btn btn-sm ${c.id === selectedCampaignId ? "btn-primary" : ""}`}
              onClick={() => setSelectedCampaignId(c.id)}
              style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
            >
              {c.mime_type.startsWith("image/") ? <ImageIcon size={13} /> : <FileText size={13} />}
              <span>{c.title}</span>
              <span style={{ opacity: 0.85, fontSize: 11.5 }}>
                ({c.completed_count}/{c.total_contacts})
              </span>
            </button>
          ))}
        </div>
      )}

      {activeCamp ? (
        <div className="card card-pad">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 14, flexWrap: "wrap", marginBottom: 14 }}>
            <div style={{ flex: "1 1 420px", display: "grid", gap: 8 }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <input
                  className="input"
                  value={editingTitle}
                  onChange={(e) => setEditingTitle(e.target.value)}
                  style={{ fontWeight: 700, fontSize: 16, width: 260 }}
                />
                <span className="badge badge-info">{activeCamp.extractor_used}</span>
                <span className="badge badge-success">
                  {activeCamp.total_contacts} contacts · {activeCamp.called_count} called
                </span>
              </div>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <input
                  className="input"
                  value={editingTopic}
                  onChange={(e) => setEditingTopic(e.target.value)}
                  placeholder="Call objective for this list..."
                  style={{ flex: "1 1 280px" }}
                />
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={savingCampaign}
                  onClick={() => saveCampaignMeta()}
                >
                  {savingCampaign ? "Saving..." : "Save Topic"}
                </button>
              </div>
              {activeCamp.document_summary && (
                <div style={{ fontSize: 13, background: "#f8fafc", padding: "8px 12px", borderRadius: 8, border: "1px solid var(--border)" }}>
                  <strong>Document Overview:</strong> {activeCamp.document_summary}
                </div>
              )}
            </div>

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <label style={{ fontSize: 12.5, display: "inline-flex", alignItems: "center", gap: 5 }}>
                <input
                  type="checkbox"
                  checked={onlyPending}
                  onChange={(e) => setOnlyPending(e.target.checked)}
                />
                Pending/Retry only
              </label>
              <label style={{ fontSize: 12.5, display: "inline-flex", alignItems: "center", gap: 5 }}>
                Gap:
                <select
                  className="input"
                  value={delaySeconds}
                  onChange={(e) => setDelaySeconds(Number(e.target.value))}
                  style={{ width: 68, padding: "4px 6px" }}
                >
                  <option value={2}>2s</option>
                  <option value={4}>4s</option>
                  <option value={8}>8s</option>
                  <option value={15}>15s</option>
                </select>
              </label>

              {activeCamp.queue_running ? (
                <button
                  type="button"
                  className="btn"
                  style={{ background: "#fee2e2", color: "#991b1b" }}
                  disabled={batchBusy}
                  onClick={() => stopQueue()}
                >
                  <Square size={14} /> Stop Queue
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={batchBusy || selectedCallCount === 0}
                  onClick={() => startCallAll()}
                >
                  <PhoneCall size={15} />{" "}
                  {batchBusy ? "Starting..." : `Call Selected (${selectedCallCount})`}
                </button>
              )}

              <button type="button" className="btn btn-sm" onClick={() => openContactModal(null)}>
                <Plus size={14} /> Add Number
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => loadDetail(activeCamp.id).catch(() => {})}
                title="Refresh results"
              >
                <RefreshCw size={14} />
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => deleteCampaign(activeCamp.id).catch(() => {})}
                title="Delete uploaded list"
              >
                <Trash2 size={14} />
              </button>
            </div>
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th style={{ width: 32 }}>✓</th>
                  <th>Contact & Number</th>
                  <th>Extracted Data (Photo/PDF)</th>
                  <th>Call Status</th>
                  <th>Kis Baat Ki / Call Result & Summary</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {contacts.length ? (
                  contacts.map((ct) => {
                    const detailEntries = Object.entries(ct.extracted_data || {}).filter(
                      ([, v]) => v !== null && v !== ""
                    );
                    const rep = ct.call_session?.report_json;
                    const summaryText =
                      ct.call_session?.ai_summary ||
                      ct.last_call_summary ||
                      ct.call_session?.error_message ||
                      "";

                    return (
                      <tr key={ct.id}>
                        <td>
                          <input
                            type="checkbox"
                            checked={ct.is_selected}
                            onChange={() => toggleContactSelect(ct)}
                          />
                        </td>
                        <td>
                          <div style={{ fontWeight: 700 }}>{ct.name || "Unknown Contact"}</div>
                          <div className="tabular" style={{ fontSize: 13, color: "var(--brand-teal)", fontWeight: 600 }}>
                            {ct.phone_number}
                          </div>
                          {ct.city && (
                            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{ct.city}</div>
                          )}
                        </td>
                        <td style={{ maxWidth: 280 }}>
                          {ct.topic_or_purpose && (
                            <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                              {ct.topic_or_purpose}
                            </div>
                          )}
                          {detailEntries.length > 0 && (
                            <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginBottom: 4 }}>
                              {detailEntries.map(([k, v]) => (
                                <span
                                  key={k}
                                  className="badge"
                                  style={{ background: "#f1f5f9", color: "#334155", fontSize: 11.5 }}
                                >
                                  {k}: {typeof v === "object" ? JSON.stringify(v) : String(v)}
                                </span>
                              ))}
                            </div>
                          )}
                          {ct.notes && (
                            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{ct.notes}</div>
                          )}
                        </td>
                        <td>
                          <span className={statusBadge(ct.call_status)}>{ct.call_status}</span>
                          {ct.call_session && ct.call_session.duration_seconds > 0 && (
                            <div className="tabular" style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                              Duration: {ct.call_session.duration_seconds}s
                            </div>
                          )}
                          {(ct.last_call_outcome || ct.call_session?.call_outcome_status) && (
                            <div style={{ fontSize: 11.5, color: "var(--text-secondary)", marginTop: 2 }}>
                              Outcome: <strong>{ct.last_call_outcome || ct.call_session?.call_outcome_status}</strong>
                            </div>
                          )}
                        </td>
                        <td style={{ maxWidth: 320 }}>
                          {summaryText ? (
                            <div style={{ fontSize: 13, lineHeight: 1.4 }}>{summaryText}</div>
                          ) : (
                            <span style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
                              {ct.call_status === "pending"
                                ? "Abhi call nahi hui"
                                : ct.call_status === "queued"
                                ? "Queue mein wait kar raha hai..."
                                : "Call chal rahi hai..."}
                            </span>
                          )}
                          {rep && (
                            <div style={{ fontSize: 12, marginTop: 6, display: "grid", gap: 2, color: "var(--text-secondary)" }}>
                              {rep.order_received && rep.order_items?.length > 0 && (
                                <div style={{ color: "#15803d", fontWeight: 600 }}>
                                  Order: {rep.order_items.map((i) => `${i.product} (${i.quantity} ${i.unit || "CB"})`).join(", ")}
                                </div>
                              )}
                              {rep.callback_time && (
                                <div>Callback: {rep.callback_time}</div>
                              )}
                              {rep.complaint && (
                                <div style={{ color: "#b91c1c" }}>Complaint: {rep.complaint}</div>
                              )}
                              {rep.questions_to_answer && (
                                <div>Question: {rep.questions_to_answer}</div>
                              )}
                            </div>
                          )}
                        </td>
                        <td>
                          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              disabled={callingId === ct.id}
                              onClick={() => callSingle(ct)}
                            >
                              <PhoneCall size={13} /> {callingId === ct.id ? "..." : "Call"}
                            </button>
                            {ct.last_call_session_id && (
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => onOpenCall(ct.last_call_session_id!)}
                                title="Open Full Live Transcript & JSON Report"
                              >
                                <MessageSquareText size={13} /> Transcript
                              </button>
                            )}
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => openContactModal(ct)}
                              title="Edit extracted details"
                            >
                              <Edit3 size={13} />
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => removeContact(ct.id).catch(() => {})}
                              title="Delete row"
                            >
                              <Trash2 size={13} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })
                ) : (
                  <tr>
                    <td colSpan={6} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                      Is file se koi phone number extract nahi hua. '+ Add Number' se manual bhi add kar sakte hain.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <div className="card card-pad" style={{ textAlign: "center", padding: 36, color: "var(--text-muted)" }}>
          Upar se koi Photo ya PDF upload karein — AI usme se saare phone numbers aur detail table mein nikal dega jahan se aap ek click mein sabko call kar sakte hain.
        </div>
      )}

      {contactModalOpen && (
        <div className="modal-backdrop">
          <div className="modal-card card-pad">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
              <h3 style={{ margin: 0 }}>{editingContact ? "Edit Extracted Contact" : "Add Number to Document List"}</h3>
              <button className="btn btn-sm" onClick={() => setContactModalOpen(false)}>
                <X size={15} />
              </button>
            </div>
            <form onSubmit={saveContact} style={{ display: "grid", gap: 12 }}>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                <div>
                  <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
                    Name / Shop
                  </label>
                  <input
                    className="input"
                    value={contactForm.name}
                    onChange={(e) => setContactForm({ ...contactForm, name: e.target.value })}
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
                    Mobile Number *
                  </label>
                  <input
                    className="input"
                    required
                    value={contactForm.phone_number}
                    onChange={(e) => setContactForm({ ...contactForm, phone_number: e.target.value })}
                    placeholder="+91XXXXXXXXXX"
                  />
                </div>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1.5fr", gap: 12 }}>
                <div>
                  <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
                    City / Area
                  </label>
                  <input
                    className="input"
                    value={contactForm.city}
                    onChange={(e) => setContactForm({ ...contactForm, city: e.target.value })}
                  />
                </div>
                <div>
                  <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
                    Call Topic / Purpose
                  </label>
                  <input
                    className="input"
                    value={contactForm.topic_or_purpose}
                    onChange={(e) =>
                      setContactForm({ ...contactForm, topic_or_purpose: e.target.value })
                    }
                  />
                </div>
              </div>
              <div>
                <label style={{ display: "block", fontSize: 13, fontWeight: 600, marginBottom: 6 }}>
                  Extracted Details / Notes (AI iske hisaab se baat karegi)
                </label>
                <textarea
                  className="textarea"
                  rows={3}
                  value={contactForm.notes}
                  onChange={(e) => setContactForm({ ...contactForm, notes: e.target.value })}
                />
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button type="button" className="btn" onClick={() => setContactModalOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary">
                  Save
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
