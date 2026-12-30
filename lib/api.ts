import type * as DTO from './contracts';
import type { OpportunityRecord } from './dashboard';

type KeyChange = { success: boolean; key: string };

/**
 * Procura API Client
 * Handles all communication with the backend API
 */

const API_BASE = import.meta.env.VITE_API_URL || '/api';

interface APIResponse<T> {
  data?: T;
  error?: string;
  status: number;
  /** Present when backend returns { data, total } for list endpoints */
  total?: number;
  /** Present when backend returns { data, checks } for get-follow-up */
  checks?: DTO.FollowUpCheck[];
  configured?: boolean;
}

async function fileDigest(file: Blob) {
  const bytes = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, '0')).join('');
}

class ProcuraAPI {
  private token: string | null = null;

  setToken(token: string) {
    this.token = token;
  }

  clearToken() {
    this.token = null;
  }

  getToken(): string | null {
    return this.token;
  }

  private async request<T>(
    method: string,
    endpoint: string,
    body?: unknown,
    retries = 2,
    timeoutMs = 30_000
  ): Promise<APIResponse<T>> {
    if (method !== 'GET') retries = 0;
    for (let attempt = 0; attempt <= retries; attempt++) {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
      try {
        const headers: Record<string, string> = {
          'Content-Type': 'application/json',
        };

        if (this.token) {
          headers['Authorization'] = `Bearer ${this.token}`;
        }

        const response = await fetch(`${API_BASE}${endpoint}`, {
          method,
          headers,
          body: body ? JSON.stringify(body) : undefined,
          signal: controller.signal,
        });

        const contentType = response.headers.get('content-type') || '';
        const data: unknown = contentType.includes('application/json')
          ? await response.json()
          : null;

        if (!response.ok) {
          const problem = data && typeof data === 'object' ? (data as Record<string, unknown>) : {};
          const reason = [problem.detail, problem.message].find(
            (value): value is string => typeof value === 'string' && value.length > 0
          );
          // Don't retry 4xx errors (client errors)
          if (response.status >= 400 && response.status < 500) {
            return {
              error: reason || `Request failed with status ${response.status}`,
              status: response.status,
              data: data as T,
            };
          }

          // Retry 5xx errors
          if (attempt < retries) {
            await new Promise((resolve) => setTimeout(resolve, 1000 * (attempt + 1))); // Exponential backoff
            continue;
          }

          return {
            error: reason || `Server error (${response.status})`,
            status: response.status,
            data: data as T,
          };
        }

        if (data === null && response.status !== 204) {
          return { error: 'Expected a JSON API response', status: response.status };
        }
        const parsed = data as Record<string, unknown> | null;
        if (parsed?.success === false || parsed?.status === 'failed') {
          return {
            error: String(parsed.error || parsed.message || 'Operation failed'),
            status: response.status,
            data: data as T,
          };
        }
        const out: APIResponse<T> = {
          data: (parsed?.data ?? data) as T,
          status: response.status,
        };
        if (typeof parsed?.configured === 'boolean') out.configured = parsed.configured;
        if (typeof parsed?.total === 'number') out.total = parsed.total;
        if (Array.isArray(parsed?.checks)) out.checks = parsed.checks;
        return out;
      } catch (error) {
        // Handle timeout and network errors
        if (error instanceof Error && error.name === 'AbortError') {
          if (attempt < retries) {
            await new Promise((resolve) => setTimeout(resolve, 1000 * (attempt + 1)));
            continue;
          }
          return {
            error: `Request timeout after ${Math.round(
              timeoutMs / 1000
            )} seconds (${method} ${endpoint})`,
            status: 0,
          };
        }

        // Retry network errors
        if (attempt < retries) {
          await new Promise((resolve) => setTimeout(resolve, 1000 * (attempt + 1)));
          continue;
        }

        return {
          error:
            error instanceof Error ? `${error.message} (${method} ${endpoint})` : 'Unknown error',
          status: 0,
        };
      } finally {
        clearTimeout(timeoutId);
      }
    }

    // Fallback (should never reach here)
    return {
      error: 'Request failed after retries',
      status: 0,
    };
  }

  // Health Check
  async healthCheck() {
    return this.request<{ status: string; version: string }>('GET', '/health');
  }

  // ============================================
  // Opportunities
  // ============================================

  async getOpportunities(params?: {
    page?: number;
    limit?: number;
    status?: string;
    source?: string;
    min_fit_score?: number;
    search?: string;
  }) {
    const query = new URLSearchParams();
    if (params?.page) query.set('page', params.page.toString());
    if (params?.limit) query.set('limit', params.limit.toString());
    if (params?.status) query.set('status', params.status);
    if (params?.source) query.set('source', params.source);
    if (params?.min_fit_score !== undefined)
      query.set('min_fit_score', params.min_fit_score.toString());
    if (params?.search) query.set('search', params.search);

    // 60 s: backend may be cold-starting on Render free tier
    return this.request<OpportunityRecord[]>(
      'GET',
      `/opportunities?${query.toString()}`,
      undefined,
      2,
      60_000
    );
  }

  async getOpportunity(id: string) {
    return this.request<OpportunityRecord>('GET', `/opportunities/${id}`);
  }

  async createOpportunity(data: {
    title: string;
    agency: string;
    external_ref: string;
    source: string;
    posted_date: string;
    due_date: string;
    description?: string;
    naics_code?: string;
    set_aside?: string;
    estimated_value?: number;
    raw_data?: Record<string, unknown>;
  }) {
    return this.request<OpportunityRecord>('POST', '/opportunities', data);
  }

  async updateOpportunity(id: string, data: Record<string, unknown>) {
    return this.request<OpportunityRecord>('PATCH', `/opportunities/${id}`, data);
  }

  async qualifyOpportunity(id: string) {
    return this.request<OpportunityRecord & DTO.Qualification>(
      'POST',
      `/opportunities/${id}/qualify`
    );
  }

  async disqualifyOpportunity(id: string, reason?: string) {
    const query = reason ? `?reason=${encodeURIComponent(reason)}` : '';
    return this.request<OpportunityRecord>('PATCH', `/opportunities/${id}/disqualify${query}`);
  }

  async triggerSync(connector_name?: string) {
    // 90 s: connectors run in parallel but external APIs can be slow
    return this.request<{ message?: string; found?: number; run_ids?: string[] }>(
      'POST',
      '/opportunities/sync',
      { connector_name },
      0,
      90_000
    );
  }

  // ============================================
  // Submissions
  // ============================================

  async getSubmissions(params?: {
    page?: number;
    limit?: number;
    status?: string;
    approval_status?: string;
    owner_id?: string;
    search?: string;
  }) {
    const query = new URLSearchParams();
    if (params?.page) query.set('page', params.page.toString());
    if (params?.limit) query.set('limit', params.limit.toString());
    if (params?.status) query.set('status', params.status);
    if (params?.approval_status) query.set('approval_status', params.approval_status);
    if (params?.owner_id) query.set('owner_id', params.owner_id);
    if (params?.search) query.set('search', params.search);

    return this.request<DTO.SubmissionSummary[]>('GET', `/submissions?${query.toString()}`);
  }

  async getSubmission(id: string) {
    return this.request<DTO.SubmissionSummary>('GET', `/submissions/${id}`);
  }

  async createSubmission(data: {
    opportunity_id: string;
    portal: string;
    due_date: string;
    title?: string;
    notes?: string;
  }) {
    return this.request<DTO.SubmissionSummary>('POST', '/submissions', data);
  }

  async updateSubmission(id: string, data: Record<string, unknown>) {
    return this.request<unknown>('PATCH', `/submissions/${id}`, data);
  }

  // ============================================
  // Connectors
  // ============================================

  async getConnectors() {
    return this.request<DTO.Connector[]>('GET', '/connectors');
  }

  async getConnector(id: string) {
    return this.request<DTO.Connector>('GET', `/connectors/${id}`);
  }

  async testConnector(id: string) {
    return this.request<unknown>('POST', `/connectors/${id}/test`);
  }

  async createConnector(data: {
    name: string;
    label?: string;
    portal_url?: string;
    auth_type: string;
    credentials: Record<string, string>;
    schedule_cron?: string;
    rate_limit_per_min?: number;
  }) {
    return this.request<unknown>('POST', '/connectors', data);
  }

  async updateConnector(id: string, data: Record<string, unknown>) {
    return this.request<unknown>('PATCH', `/connectors/${id}`, data);
  }

  async rotateConnectorCredentials(id: string, newCredentials: Record<string, string>) {
    return this.request<unknown>('POST', `/connectors/${id}/rotate`, newCredentials);
  }

  async revokeConnector(id: string) {
    return this.request<unknown>('DELETE', `/connectors/${id}`);
  }

  async getConnectorRuns(id: string, limit: number = 50) {
    return this.request<DTO.ConnectorRun[]>('GET', `/connectors/${id}/runs?limit=${limit}`);
  }

  // ============================================
  // Audit Logs
  // ============================================

  async getAuditLogs(params?: { submission_id?: string; portal?: string; limit?: number }) {
    const query = new URLSearchParams();
    if (params?.limit) query.set('limit', params.limit.toString());
    if (params?.submission_id) query.set('submission_id', params.submission_id);
    if (params?.portal) query.set('portal', params.portal);

    return this.request<Record<string, unknown>[]>('GET', `/audit-logs?${query.toString()}`);
  }

  async verifyAuditLog(id: string) {
    return this.request<{ success: boolean; message?: string }>('GET', `/audit-logs/${id}/verify`);
  }

  // ============================================
  // Feeds
  // ============================================

  async getNewsFeed(params?: { q?: string; days?: number; page_size?: number }) {
    const query = new URLSearchParams();
    if (params?.q) query.set('q', params.q);
    if (params?.days !== undefined) query.set('days', params.days.toString());
    if (params?.page_size !== undefined) query.set('page_size', params.page_size.toString());

    const qs = query.toString();
    return this.request<DTO.NewsFeedData>('GET', `/feeds/news${qs ? `?${qs}` : ''}`);
  }

  // ============================================
  // Admin
  // ============================================

  async getAdminMetrics() {
    return this.request<DTO.AdminMetrics>('GET', '/admin/metrics');
  }

  async getSystemSettings() {
    return this.request<unknown>('GET', '/admin/settings');
  }

  async updateSystemSetting(key: string, value: unknown) {
    return this.request<unknown>('PUT', `/admin/settings/${key}`, { value });
  }

  async getFeatureFlags() {
    return this.request<unknown>('GET', '/admin/feature-flags');
  }

  async updateFeatureFlag(key: string, enabled: boolean, description?: string) {
    return this.request<unknown>('PUT', `/admin/feature-flags/${key}`, { enabled, description });
  }

  async getDiscoveryConfig() {
    return this.request<DTO.DiscoveryConfig>('GET', '/admin/discovery/config');
  }

  async updateDiscoveryConfig(config: { settings: Record<string, unknown> }) {
    return this.request<unknown>('PUT', '/admin/discovery/config', config);
  }

  async triggerDiscovery(source?: string) {
    return this.request<unknown>('POST', '/admin/discovery/trigger', { source });
  }

  async getAIConfig() {
    return this.request<DTO.AIConfig>('GET', '/admin/ai/config');
  }

  async testAIConnection() {
    return this.request<unknown>('POST', '/admin/ai/test');
  }

  async getWorkflowConfig() {
    return this.request<unknown>('GET', '/admin/workflows/config');
  }

  async updateWorkflowConfig(config: {
    autonomy_enabled: boolean;
    autonomy_threshold: number;
    approval_steps?: unknown[];
  }) {
    return this.request<unknown>('PUT', '/admin/workflows/config', config);
  }

  async getSystemSetting(key: string) {
    return this.request<unknown>('GET', `/admin/settings/${key}`);
  }

  async deleteSystemSetting(key: string) {
    return this.request<unknown>('DELETE', `/admin/settings/${key}`);
  }

  async getJobs(status?: string) {
    const query = status ? `?status=${status}` : '';
    return this.request<unknown>('GET', `/admin/jobs${query}`);
  }

  async retryJob(jobId: string) {
    return this.request<unknown>('POST', `/admin/jobs/${jobId}/retry`);
  }

  async clearCache(cacheType: 'llm' | 'all') {
    return this.request<unknown>('POST', `/admin/cache/clear?cache_type=${cacheType}`);
  }

  // ============================================
  // Export
  // ============================================

  async exportOpportunities(format: 'json' | 'csv' = 'json') {
    return this.request<unknown>('GET', `/admin/export/opportunities?format=${format}`);
  }

  async exportSubmissions(format: 'json' | 'csv' = 'json') {
    return this.request<unknown>('GET', `/admin/export/submissions?format=${format}`);
  }

  async exportAuditLogs(format: 'json' | 'csv' = 'json') {
    return this.request<Record<string, unknown>[]>(
      'GET',
      `/admin/export/audit-logs?format=${format}`
    );
  }

  // ============================================
  // Users (Admin only)
  // ============================================

  async getUsers() {
    return this.request<DTO.User[]>('GET', '/admin/users');
  }

  async getUser(id: string) {
    return this.request<Pick<DTO.User, 'id' | 'role' | 'email'>>('GET', `/admin/users/${id}`);
  }

  async updateUser(id: string, data: Record<string, unknown>) {
    return this.request<unknown>('PATCH', `/admin/users/${id}`, data);
  }

  async inviteUser(email: string, role: string) {
    return this.request<unknown>('POST', '/admin/users/invite', { email, role });
  }

  async deleteUser(id: string) {
    return this.request<unknown>('DELETE', `/admin/users/${id}`);
  }

  // ============================================
  // Settings
  // ============================================

  async getAPIKeys() {
    return this.request<{ keys: Record<string, DTO.APIKeyInfo> }>('GET', '/settings/api-keys');
  }

  async updateAPIKey(keyName: string, value: string) {
    return this.request<KeyChange>('PUT', `/settings/api-keys/${keyName}`, { value });
  }

  async bulkUpdateAPIKeys(keys: Record<string, string>) {
    return this.request<unknown>('PUT', '/settings/api-keys', { keys });
  }

  async deleteAPIKey(keyName: string) {
    return this.request<KeyChange>('DELETE', `/settings/api-keys/${keyName}`);
  }

  async testAPIKey(keyName: string) {
    return this.request<{ success: boolean; message?: string; model?: string; provider?: string }>(
      'POST',
      `/settings/api-keys/${keyName}/test`
    );
  }

  async getGeneralSettings() {
    return this.request<DTO.GeneralSettings>('GET', '/settings/general');
  }

  async updateGeneralSettings(data: {
    llm_provider?: string;
    llm_model?: string;
    llm_temperature?: number;
    llm_max_tokens?: number;
  }) {
    return this.request<{ success: boolean; updated: Partial<DTO.GeneralSettings> }>(
      'PUT',
      '/settings/general',
      data
    );
  }

  async reloadSettings() {
    return this.request<unknown>('POST', '/settings/reload');
  }

  async getAutomationStatus() {
    return this.request<Record<string, boolean>>('GET', '/settings/automation/status');
  }

  async approveSubmission(id: string, step: string, version: number, notes?: string) {
    const query = new URLSearchParams();
    query.set('step', step);
    query.set('version', String(version));
    if (notes) query.set('notes', notes);
    return this.request<unknown>('POST', `/submissions/${id}/approve?${query.toString()}`);
  }

  async rejectSubmission(id: string, reason: string, version: number) {
    return this.request<unknown>(
      'POST',
      `/submissions/${id}/reject?version=${version}&reason=${encodeURIComponent(reason)}`
    );
  }

  async finalizeSubmission(id: string, dry_run: boolean = false) {
    return this.request<{ status: string; run_id?: string }>(
      'POST',
      `/submissions/${id}/finalize?dry_run=${dry_run}`
    );
  }

  async recordReceipt(
    id: string,
    handoff: { id: string; package_sha256: string; state: string },
    reference: string
  ) {
    const query = String(handoff.state === 'needs_review');
    return this.request('POST', '/submissions/' + id + '/receipt?verify=' + query, {
      reference,
      handoff_id: handoff.id,
      package_sha256: handoff.package_sha256,
    });
  }

  private async downloadVerified(path: string, name: string, mime: string, digest: string) {
    if (!this.token || !/^[a-f0-9]{64}$/.test(digest)) {
      throw new Error('Download blocked. Refresh and verify access and file details.');
    }
    const response = await fetch(API_BASE + path, {
      headers: { Authorization: 'Bearer ' + this.token },
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(120_000),
    });
    if (response.status !== 200 || response.headers.get('content-type')?.split(';')[0] !== mime) {
      throw new Error('Download blocked. Check access and file verification.');
    }
    const blob = await response.blob();
    if ((await fileDigest(blob)) !== digest) {
      throw new Error('Download blocked. The file does not match the recorded SHA-256.');
    }
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = name.replace(/[^a-zA-Z0-9_.-]/g, '_');
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  async downloadAttachment(id: string, fileId: string, name: string, digest: string) {
    return this.downloadVerified(
      `/submissions/${id}/files/${fileId}`,
      name,
      'application/octet-stream',
      digest
    );
  }

  async exportPackage(id: string, digest: string) {
    return this.downloadVerified(
      `/submissions/${id}/package`,
      `proposal-${id}.zip`,
      'application/zip',
      digest
    );
  }

  async saveSections(id: string, version: number, sections: Record<string, unknown>) {
    return this.request('PATCH', '/submissions/' + id + '/sections?version=' + version, sections);
  }

  async updateSubmissionTask(submissionId: string, taskId: string, completed: boolean) {
    return this.request<unknown>(
      'PATCH',
      `/submissions/${submissionId}/tasks/${taskId}?completed=${completed}`
    );
  }

  async syncSubmissionOpportunity(submissionId: string) {
    return this.request<unknown>('POST', `/submissions/${submissionId}/sync-opportunity`);
  }

  // ============================================
  // Document Library
  // ============================================

  async listDocuments(params?: {
    category?: string;
    search?: string;
    tags?: string;
    page?: number;
    limit?: number;
  }) {
    const query = new URLSearchParams();
    if (params?.category) query.set('category', params.category);
    if (params?.search) query.set('search', params.search);
    if (params?.tags) query.set('tags', params.tags);
    if (params?.page) query.set('page', String(params.page));
    if (params?.limit) query.set('limit', String(params.limit));
    return this.request<DTO.LibraryDocument[]>('GET', `/documents?${query.toString()}`);
  }

  async getDocument(id: string) {
    return this.request<DTO.LibraryDocument>('GET', `/documents/${id}`);
  }

  private async uploadVerified(path: string, body: FormData, submissionId?: string) {
    const file = body.get('file');
    const token = this.token;
    if (!token || !(file instanceof File) || !file.size || file.size > 50 * 1024 * 1024) {
      return { error: 'Sign in and select a nonempty file up to 50 MB.', data: null };
    }
    const error = 'Upload unconfirmed. Refresh and check the file list before retrying.';
    try {
      const digest = await fileDigest(file);
      if (token !== this.token) return { error: 'Session changed. Please sign in.', data: null };
      const response = await fetch(API_BASE + path, {
        method: 'POST',
        headers: { Authorization: 'Bearer ' + token },
        body,
        redirect: 'error',
        signal: AbortSignal.timeout(120_000),
      });
      const mime = response.headers.get('content-type')?.split(';')[0];
      if (mime !== 'application/json') return { error, data: null };
      const data = await response.json();
      if (
        response.status !== 201 ||
        typeof data?.id !== 'string' ||
        !data.id ||
        data.scan_status !== 'clean' ||
        data.content_sha256 !== digest ||
        data.file_size !== file.size ||
        (submissionId && data.submission_id !== submissionId)
      ) {
        const detail = response.status >= 400 && response.status < 500 && data?.detail;
        return { error: typeof detail === 'string' ? detail : error, data: null };
      }
      return { data, error: null };
    } catch {
      return { error, data: null };
    }
  }

  async uploadSubmissionFile(id: string, file: File) {
    const body = new FormData();
    body.append('file', file);
    return this.uploadVerified(`/submissions/${id}/files`, body, id);
  }

  async uploadDocument(formData: FormData) {
    return this.uploadVerified('/documents', formData);
  }

  async uploadDocumentVersion(documentId: string, formData: FormData) {
    return this.uploadVerified(`/documents/${documentId}/new-version`, formData);
  }

  async updateDocument(id: string, data: Record<string, unknown>) {
    const query = new URLSearchParams();
    Object.entries(data).forEach(([k, v]) => {
      if (v !== undefined) query.set(k, String(v));
    });
    return this.request<unknown>('PATCH', `/documents/${id}?${query.toString()}`);
  }

  async deleteDocument(id: string) {
    return this.request<{ status: string }>('DELETE', `/documents/${id}`);
  }

  async linkDocumentToSubmission(documentId: string, submissionId: string, notes?: string) {
    const query = notes ? `?notes=${encodeURIComponent(notes)}` : '';
    return this.request<unknown>('POST', `/documents/${documentId}/link/${submissionId}${query}`);
  }

  async unlinkDocumentFromSubmission(documentId: string, submissionId: string) {
    return this.request<unknown>('DELETE', `/documents/${documentId}/link/${submissionId}`);
  }

  // ============================================
  // Follow-ups
  // ============================================

  async listFollowUps(params?: { status?: string; submission_id?: string; page?: number }) {
    const query = new URLSearchParams();
    if (params?.status) query.set('status', params.status);
    if (params?.submission_id) query.set('submission_id', params.submission_id);
    if (params?.page) query.set('page', String(params.page));
    return this.request<DTO.FollowUp[]>('GET', `/follow-ups?${query.toString()}`);
  }

  async getFollowUp(id: string) {
    return this.request<DTO.FollowUp>('GET', `/follow-ups/${id}`);
  }

  async createFollowUp(submissionId: string, checkIntervalHours: number = 24) {
    return this.request<unknown>(
      'POST',
      `/follow-ups?submission_id=${submissionId}&check_interval_hours=${checkIntervalHours}`
    );
  }

  async updateFollowUp(
    id: string,
    data: { status_update?: string; auto_check?: boolean; check_interval_hours?: number }
  ) {
    const query = new URLSearchParams();
    Object.entries(data).forEach(([k, v]) => {
      if (v !== undefined) query.set(k, String(v));
    });
    return this.request<unknown>('PATCH', `/follow-ups/${id}?${query.toString()}`);
  }

  async triggerFollowUpCheck(id: string) {
    return this.request<unknown>('POST', `/follow-ups/${id}/check-now`);
  }

  async deleteFollowUp(id: string) {
    return this.request<unknown>('DELETE', `/follow-ups/${id}`);
  }

  // ============================================
  // Correspondence
  // ============================================

  async listCorrespondence(params?: {
    type?: string;
    status?: string;
    submission_id?: string;
    search?: string;
    page?: number;
  }) {
    const query = new URLSearchParams();
    if (params?.type) query.set('type', params.type);
    if (params?.status) query.set('status', params.status);
    if (params?.submission_id) query.set('submission_id', params.submission_id);
    if (params?.search) query.set('search', params.search);
    if (params?.page) query.set('page', String(params.page));
    return this.request<DTO.CorrespondenceItem[]>('GET', `/correspondence?${query.toString()}`);
  }

  async getCorrespondenceStats() {
    return this.request<DTO.CorrespondenceStats>('GET', '/correspondence/stats');
  }

  async getCorrespondence(id: string) {
    return this.request<DTO.CorrespondenceItem>('GET', `/correspondence/${id}`);
  }

  async createCorrespondence(data: {
    submission_id?: string;
    opportunity_id?: string;
    type: string;
    subject: string;
    body?: string;
    source?: string;
    sender?: string;
    award_amount?: number;
    contract_number?: string;
  }) {
    return this.request<unknown>('POST', '/correspondence', data);
  }

  async updateCorrespondenceStatus(id: string, status: string) {
    return this.request<unknown>('PATCH', `/correspondence/${id}/status?new_status=${status}`);
  }

  async respondToCorrespondence(id: string, notes: string) {
    return this.request<unknown>('POST', `/correspondence/${id}/respond`, {
      response_notes: notes,
    });
  }

  async aiAnalyzeCorrespondence(id: string) {
    return this.request<unknown>('POST', `/correspondence/${id}/ai-analyze`);
  }

  // ============================================
  // Notifications
  // ============================================

  async listNotifications(unreadOnly: boolean = false, page: number = 1) {
    return this.request<DTO.Notification[]>(
      'GET',
      `/correspondence/notifications/list?unread_only=${unreadOnly}&page=${page}`
    );
  }

  async markNotificationRead(id: string) {
    return this.request<unknown>('PATCH', `/correspondence/notifications/${id}/read`);
  }

  async markAllNotificationsRead() {
    return this.request<unknown>('POST', '/correspondence/notifications/mark-all-read');
  }

  // ============================================
  // Company Profile
  // ============================================

  async getCompanyProfile() {
    return this.request<DTO.CompanyProfileData>('GET', '/company-profile');
  }

  async saveCompanyProfile(profile: {
    company_name: string;
    cage_code?: string;
    uei_number?: string;
    duns_number?: string;
    naics_codes: string[];
    certifications: string[];
    set_aside_types: string[];
    size_standard?: string;
    primary_location?: string;
    capabilities: string;
    keywords: string[];
    past_performance: Array<{
      title: string;
      agency: string;
      contract_number?: string;
      value?: number;
      period?: string;
      description?: string;
      naics_code?: string;
    }>;
    min_contract_value?: number;
    max_contract_value?: number;
    preferred_agencies: string[];
    excluded_set_asides: string[];
  }) {
    return this.request<unknown>('PUT', '/company-profile', profile);
  }

  // ============================================
  // AI Proposal Generation
  // ============================================

  async generateProposalSection(submissionId: string, section: string, provider?: string) {
    return this.request<{ section: string; content: string; status: string }>(
      'POST',
      `/submissions/${submissionId}/generate-section`,
      { section, provider }
    );
  }

  async generateFullProposal(submissionId: string, sections?: string[], provider?: string) {
    return this.request<{
      sections: Record<string, { content: string; status: string }>;
      status: string;
    }>('POST', `/submissions/${submissionId}/generate-proposal`, { sections, provider });
  }

  // ============================================
  // Pipeline
  // ============================================

  async getPipelineView() {
    return this.request<{
      stages: Record<string, DTO.PipelineCard[]>;
      totals: Record<string, number>;
      pipeline_config: {
        mode: string;
        fit_threshold: number;
        auto_threshold: number;
        max_auto_value: number;
      };
    }>('GET', '/submissions/pipeline');
  }

  async getPipelineConfig() {
    return this.request<{
      mode: string;
      fit_threshold: number;
      auto_threshold: number;
      max_auto_value: number;
    }>('GET', '/admin/pipeline/config');
  }

  async updatePipelineConfig(config: {
    mode?: 'manual' | 'supervised' | 'autonomous';
    fit_threshold?: number;
    auto_threshold?: number;
    max_auto_value?: number;
  }) {
    return this.request<unknown>('PUT', '/admin/pipeline/config', config);
  }

  // ============================================
  // Market Intelligence
  // ============================================

  async getMarketSummary(naics_codes: string) {
    return this.request<DTO.SummaryData>(
      'GET',
      `/market-intel/summary?naics_codes=${encodeURIComponent(naics_codes)}`
    );
  }

  async getNaicsAnalysis(naics_code: string, fiscal_year?: number, limit: number = 10) {
    const query = new URLSearchParams({ limit: String(limit) });
    if (fiscal_year) query.set('fiscal_year', String(fiscal_year));
    return this.request<DTO.NaicsData>(
      'GET',
      `/market-intel/naics/${naics_code}?${query.toString()}`
    );
  }

  async getIncumbents(naics_codes: string, limit: number = 15) {
    return this.request<DTO.IncumbentData>(
      'GET',
      `/market-intel/incumbents?naics_codes=${encodeURIComponent(naics_codes)}&limit=${limit}`
    );
  }

  async getAgencyTrend(name: string, years: number = 3) {
    return this.request<DTO.AgencyTrendData>(
      'GET',
      `/market-intel/agency?name=${encodeURIComponent(name)}&years=${years}`
    );
  }
}

// Export singleton instance
export const api = new ProcuraAPI();
export default api;
