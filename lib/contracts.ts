// Response shapes shared between the API client and views.
export interface User {
  id: string;
  name: string;
  email: string;
  role: string;
  status: 'active' | 'pending' | 'disabled';
  lastLogin?: string;
}

export interface DiscoverySource {
  name: string;
  enabled: boolean;
  last_sync?: string | null;
  status: 'healthy' | 'error' | 'disabled' | 'pending';
}

export interface AIConfig {
  provider: string;
  model: string;
  model_approved?: boolean;
  providers_available?: Record<string, boolean>;
  qualification_threshold?: number;
  auto_qualify_above?: number;
  auto_reject_below?: number;
}

export interface DiscoveryConfig {
  sources: DiscoverySource[];
  naics_filters?: string[];
  schedule?: string;
}

export interface Connector {
  id: string;
  name: string;
  label?: string;
  portal_url?: string;
  auth_type: string;
  status: string;
  rate_limit_per_min?: number;
  schedule_cron?: string;
  last_run_at?: string;
  error_count?: number;
  created_at?: string;
}

export interface ConnectorRun {
  id: string;
  connector_id: string;
  status: string;
  started_at: string;
  finished_at?: string;
  records_found?: number;
  error_message?: string;
}

export interface AdminMetrics {
  total_opportunities?: number;
  active_submissions?: number;
  ai_qualifications?: number;
  system_uptime?: string;
}

export interface SummaryData {
  fiscal_year: number;
  naics_codes: string[];
  by_naics: Array<{ naics: string; total_spend: number | null; top_agency: string }>;
  total_addressable_market: number;
  insight: string;
}

export interface NaicsData {
  naics_code: string;
  fiscal_year: number;
  total_federal_spend: number;
  top_agencies: Array<{ name: string; amount: number; count: number }>;
  top_vendors: Array<{ name: string; amount: number; uei?: string }>;
  insight: string;
}

export interface IncumbentData {
  naics_codes: string[];
  fiscal_year: number;
  incumbents: Array<{ rank: number; name: string; amount: number; uei?: string }>;
  insight: string;
}

export interface AgencyTrendData {
  agency: string;
  years_analyzed: number;
  trend: Array<{ fiscal_year: number; obligations: number | null; award_count: number | null }>;
  direction: string;
  insight: string;
}

export interface PastPerformanceEntry {
  title: string;
  agency: string;
  contract_number?: string;
  value?: number;
  period?: string;
  description?: string;
  naics_code?: string;
}

export interface CompanyProfileData {
  company_name: string;
  cage_code: string;
  uei_number: string;
  duns_number: string;
  naics_codes: string[];
  certifications: string[];
  set_aside_types: string[];
  size_standard: string;
  primary_location: string;
  capabilities: string;
  keywords: string[];
  past_performance: PastPerformanceEntry[];
  min_contract_value?: number;
  max_contract_value?: number;
  preferred_agencies: string[];
  excluded_set_asides: string[];
}

export type PipelineCard = {
  id: string;
  title: string;
  agency: string;
  fit_score?: number | null;
  due_date?: string | null;
  estimated_value?: number | null;
  source?: string;
  submission_id?: string | null;
  submission_status?: string | null;
};

export interface APIKeyInfo {
  label: string;
  category: string;
  description: string;
  configured: boolean;
  source: string | null;
}

export interface GeneralSettings {
  freellmapi_sandbox?: boolean;
  llm_provider: string;
  llm_model: string;
  llm_temperature: number;
  llm_max_tokens: number;
  environment: string;
  debug: boolean;
}

export interface Notification {
  id: string;
  title: string;
  body: string;
  type: string;
  priority: string;
  read: boolean;
  action_url?: string;
  created_at: string;
}

export interface Article {
  title: string;
  description: string | null;
  url: string;
  urlToImage: string | null;
  publishedAt: string;
  source: { name: string };
  author: string | null;
}

export interface NewsFeedData {
  totalResults: number;
  articles: Article[];
}

export interface SubmissionSummary {
  id: string;
  title?: string;
  status?: string;
  approval_status?: string;
  due_date?: string;
  estimated_value?: number | null;
  opportunity?: { external_ref?: string; agency?: string; id: string } | null;
  owner?: { full_name?: string; email: string } | null;
}

export interface LibraryDocument {
  id: string;
  name: string;
  file_name: string;
  file_size: number;
  category: string;
  tags?: string[];
  description?: string;
  uploaded_by: string;
  usage_count?: number;
  version: number;
}

export interface CorrespondenceItem {
  id: string;
  subject: string;
  sender: string;
  status: string;
  type: string;
  body: string;
  created_at: string;
  received_at?: string;
  responded_at: string | null;
  contract_number?: string;
  award_amount?: number;
  response_notes?: string;
  submission?: { title: string };
  ai_summary?: string;
  ai_suggested_actions?: string[];
}

export interface CorrespondenceStats {
  total: number;
  unread: number;
  action_required: number;
  awards: number;
  by_status?: Record<string, number>;
}

export interface FollowUp {
  id: string;
  status: string;
  auto_check: boolean;
  checks_performed: number;
  max_checks: number;
  check_type: string;
  next_check_at: string;
  portal_status?: string;
  ai_change_summary?: string;
  submission?: { title: string; portal: string };
  opportunity?: { title: string; agency: string };
}

export interface FollowUpCheck {
  id: string;
  checked_at: string;
  changes_detected: boolean;
  status_found: string;
  check_type: string;
  ai_analysis?: string;
}

export interface Qualification {
  fit_score?: number;
  qualification_reason?: string;
  ai_summary?: string;
  strengths?: string[];
  risks?: string[];
}
