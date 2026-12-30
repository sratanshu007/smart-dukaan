export interface DistributorOrderItem {
  product: string;
  quantity: string;
  unit: string;
  delivery_by: string;
  notes: string;
}

export interface DistributorReportJson {
  date: string;
  distributor_name: string;
  city: string;
  call_status: string;
  order_received: boolean;
  order_items: DistributorOrderItem[];
  callback_time: string;
  complaint: string;
  questions_to_answer: string;
  summary: string;
}

export interface Distributor {
  id: number;
  name: string;
  phone_number: string;
  city: string;
  area: string;
  preferred_call_time: string;
  notes: string;
  is_active: boolean;
  last_called_at: string | null;
  last_call_status: string;
  created_at: string | null;
}

export interface CallSession {
  id: number;
  call_uuid: string;
  stream_id: string | null;
  caller_number: string;
  called_number: string;
  customer_name?: string;
  customer_phone?: string;
  direction: string;
  distributor_id?: number | null;
  distributor_city?: string;
  call_outcome_status?: string;
  callback_time?: string;
  questions_to_answer?: string;
  report_json?: DistributorReportJson | null;
  outbound_purpose?: string;
  outbound_context?: string;
  outbound_opening_line?: string;
  plivo_request_uuid?: string | null;
  related_enquiry_id?: number | null;
  related_callback_id?: number | null;
  status: string;
  detected_language: string;
  recording_consent_announced: boolean;
  started_at: string | null;
  answered_at: string | null;
  ended_at: string | null;
  duration_seconds: number;
  hangup_cause: string | null;
  call_classification?: string | null;
  ended_by_ai?: boolean;
  end_call_reason?: string | null;
  transfer_status: string | null;
  transfer_target: string | null;
  ai_summary: string | null;
  customer_sentiment: string | null;
  tool_calls_count: number;
  gemini_model_used: string;
  error_message: string | null;
}

export interface TranscriptTurn {
  id: number;
  speaker: "caller" | "assistant" | "tool" | "system";
  text: string;
  tool_name: string | null;
  tool_payload: Record<string, unknown> | null;
  timestamp: string | null;
}

export interface NotificationDelivery {
  id: number;
  enquiry_id: number | null;
  callback_id: number | null;
  channel: "whatsapp" | "sms";
  provider: string;
  recipient_type?: "owner" | "customer";
  recipient: string;
  message_body: string;
  status: "pending" | "queued" | "sent" | "failed";
  attempts: number;
  provider_message_id: string | null;
  last_error: string | null;
  sent_at: string | null;
  created_at: string | null;
}

export interface CustomerEnquiry {
  id: number;
  enquiry_code: string;
  call_session_id: number | null;
  customer_name: string;
  phone_number: string;
  alternate_phone?: string;
  email?: string;
  whatsapp_number: string;
  requirement_type?: string;
  product_interested: string;
  platform_target?: string;
  brand_preference: string;
  budget_inr: number | null;
  budget_formatted: string | null;
  quantity: number;
  quantity_text: string;
  specifications: string;
  business_problem?: string;
  expected_solution?: string;
  important_features?: string;
  current_workflow_tools?: string;
  customer_message?: string;
  lead_category?: string;
  order_purpose?: string;
  business_name?: string;
  delivery_city?: string;
  delivery_state?: string;
  delivery_pincode?: string;
  unit_price_inr?: number | null;
  estimated_total_inr?: number | null;
  estimated_total_formatted?: string | null;
  complaint_details?: string;
  order_reference?: string;
  order_items_json?: DistributorOrderItem[];
  questions_to_answer?: string;
  callback_time?: string;
  project_application: string;
  delivery_location: string;
  additional_instructions: string;
  requirement: string;
  ai_summary: string;
  action_required: string;
  callback_requested: boolean;
  whatsapp_summary_sent: boolean;
  customer_confirmed: boolean;
  follow_up_required: boolean;
  status: string;
  created_at: string | null;
  notifications?: NotificationDelivery[];
}

export interface CallbackRequest {
  id: number;
  enquiry_id: number | null;
  call_session_id: number | null;
  customer_name: string;
  phone_number: string;
  reason: string;
  preferred_time: string;
  priority: string;
  assigned_manager_phone: string;
  transfer_attempted: boolean;
  transfer_result: string | null;
  status: string;
  notes: string;
  created_at: string | null;
}

export interface Product {
  id: number;
  sku: string;
  name: string;
  brand: string;
  model: string;
  category: string;
  mrp_inr: number;
  discount_percent: number;
  discount_label: string;
  selling_price_inr: number;
  selling_price_formatted: string;
  mrp_formatted: string;
  savings_formatted: string;
  stock_quantity: number;
  in_stock: boolean;
  stock_status: string;
  specifications: Record<string, string>;
  description: string;
  warranty: string;
  highlights: string[];
  is_demo_data: boolean;
}

export interface StoreSettings {
  store_name: string;
  address: string;
  opening_hours: string;
  support_email: string;
  contact_number: string;
  official_whatsapp_number: string;
  brands_dealt_in: string;
  delivery_availability: string;
  payment_options: string;
  business_info: string;
  greeting_text: string;
  system_prompt_extra: string;
  custom_system_prompt?: string;
  custom_catalogue_text?: string;
  agent_name?: string;
  voice_engine_mode?: string;
  free_llm_provider?: string;
  ollama_base_url?: string;
  ollama_model?: string;
  groq_api_key?: string;
  groq_model?: string;
  free_tts_provider?: string;
  free_tts_voice?: string;
  free_stt_language?: string;
  recording_notice_enabled: boolean;
  recording_notice_text: string;
  gemini_model: string;
  gemini_voice: string;
  manager_name: string;
  manager_phone: string;
  manager_available: boolean;
  owner_phone: string;
  whatsapp_enabled: boolean;
  sms_enabled: boolean;
  language_mode: string;
  updated_at: string | null;
}

export interface SystemStatus {
  database: { backend: string; connected: boolean };
  redis: { connected: boolean; mode: string };
  gemini: {
    configured: boolean;
    connected: boolean;
    model: string;
    status: string;
    message: string;
    available_live_candidates?: string[];
  };
  free_voice?: {
    mode: string;
    selected_llm_provider: string;
    demo_builtin_ready: boolean;
    groq_ready: boolean;
    ollama_ready: boolean;
    gemini_text_ready: boolean;
    edge_tts_installed: boolean;
    tts_provider: string;
    tts_voice: string;
    stt_provider: string;
    stt_language: string;
  };
  plivo: {
    configured: boolean;
    connected: boolean;
    status: string;
    account_name?: string;
    number_verified?: boolean;
    message: string;
    compliance: {
      plivo_credentials_set: boolean;
      plivo_number_configured: boolean;
      plivo_number: string | null;
      https_webhook_url_ready: boolean;
      public_base_url: string;
      signature_verification_enforced: boolean;
      outbound_ready?: boolean;
      number_series_warning: string | null;
      india_requirements: Array<{
        code: string;
        title: string;
        detail: string;
        requires_manual_verification: boolean;
      }>;
    };
  };
  notifications: {
    whatsapp_configured: boolean;
    sms_provider: string;
    msg91_configured: boolean;
    plivo_sms_configured: boolean;
    owner_phone_set: boolean;
  };
  audio_bridge: {
    plivo_stream_content_type: string;
    plivo_l16_endianness: string;
    gemini_input_format: string;
    gemini_output_format: string;
  };
}

export interface DocumentCallSessionSnapshot {
  id: number;
  status: string;
  duration_seconds: number;
  ai_summary: string;
  call_outcome_status: string;
  call_classification: string;
  report_json?: DistributorReportJson | null;
  callback_time: string;
  questions_to_answer: string;
  error_message: string;
  started_at: string | null;
  ended_at: string | null;
}

export interface DocumentContact {
  id: number;
  campaign_id: number;
  name: string;
  phone_number: string;
  raw_phone: string;
  city: string;
  topic_or_purpose: string;
  extracted_data: Record<string, unknown>;
  notes: string;
  call_status: string;
  last_call_session_id: number | null;
  last_call_summary: string;
  last_call_outcome: string;
  is_selected: boolean;
  call_session: DocumentCallSessionSnapshot | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface DocumentCampaign {
  id: number;
  title: string;
  filename: string;
  mime_type: string;
  file_size_bytes: number;
  document_summary: string;
  call_topic: string;
  extractor_used: string;
  total_contacts: number;
  called_count: number;
  completed_count: number;
  pending_count: number;
  queue_running: boolean;
  created_at: string | null;
  updated_at: string | null;
}
