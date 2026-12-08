/**
 * API Integration Layer for DNSC e-Clearance Hub
 * All HTTP calls to the Hub REST API (/api/v1)
 */

const API_BASE = (typeof import.meta !== 'undefined' && import.meta.env?.VITE_API_BASE)
  || 'http://127.0.0.1:8000/api/v1';

const TOKEN_KEY = 'hub_token';

export const api = {
  /**
   * Get the current auth token from sessionStorage
   */
  getToken() {
    return sessionStorage.getItem(TOKEN_KEY);
  },

  /**
   * Set the auth token in sessionStorage
   */
  setToken(token) {
    sessionStorage.setItem(TOKEN_KEY, token);
  },

  /**
   * Clear the auth token
   */
  clearToken() {
    sessionStorage.removeItem(TOKEN_KEY);
  },

  /**
   * Build authorization header
   */
  authHeader() {
    const token = this.getToken();
    return token ? { 'Authorization': `Bearer ${token}` } : {};
  },

  /**
   * Core request method with error handling
   */
  async request(path, options = {}) {
    const url = `${API_BASE}${path}`;
    const headers = {
      'Accept': 'application/json',
      'Content-Type': 'application/json',
      ...this.authHeader(),
      ...(options.headers || {})
    };

    try {
      const response = await fetch(url, {
        ...options,
        headers
      });

      // Handle 204 No Content
      if (response.status === 204) {
        return null;
      }

      // Parse JSON response
      const data = await response.json().catch(() => ({}));

      // Handle error responses
      if (!response.ok) {
        const error = new Error(data.error?.message || `HTTP ${response.status}`);
        error.code = data.error?.code || `HTTP_${response.status}`;
        error.status = response.status;
        error.data = data;
        throw error;
      }

      return data;
    } catch (err) {
      // Network or parsing error
      if (err.name === 'TypeError' && err.message.includes('fetch')) {
        const error = new Error('Cannot connect to the Hub API. Is the server running?');
        error.code = 'CONNECTION_ERROR';
        error.status = 0;
        throw error;
      }
      throw err;
    }
  },

  // ==================== Auth ====================

  /**
   * Login with username and password
   */
  async login(username, password) {
    const data = await this.request('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password })
    });

    if (data?.token) {
      this.setToken(data.token);
    }
    return data;
  },

  /**
   * Logout - revoke token on server and clear local storage
   */
  async logout() {
    try {
      await this.request('/auth/logout', { method: 'POST' });
    } finally {
      this.clearToken();
    }
  },

  // ==================== Clearance ====================

  /**
   * Get clearance for a student
   */
  async getClearance(studentId) {
    return this.request(`/students/${encodeURIComponent(studentId)}/clearance`);
  },

  // ==================== Holds ====================

  /**
   * Add a hold for a student
   */
  async addHold(studentId, office, reason) {
    return this.request(`/students/${encodeURIComponent(studentId)}/holds`, {
      method: 'POST',
      body: JSON.stringify({ office, reason })
    });
  },

  /**
   * Release a hold
   */
  async releaseHold(holdId) {
    return this.request(`/holds/${encodeURIComponent(holdId)}/release`, {
      method: 'POST'
    });
  },

  // ==================== Imports ====================

  /**
   * List recent import runs
   */
  async getImports(limit = 20) {
    return this.request(`/imports?limit=${limit}`);
  },

  // ==================== Deadline ====================

  /**
   * Calculate working-day deadline
   */
  async getDeadline(start, days) {
    const params = new URLSearchParams({ start, days: String(days) });
    return this.request(`/deadline?${params}`);
  },

  // ==================== Sync ====================

  /**
   * Trigger Registrar sync
   */
  async syncRegistrar() {
    return this.request('/sync/registrar', { method: 'POST' });
  },

  // ==================== Exports ====================

  /**
   * Export clearance report (returns blob for download)
   */
  async exportClearance(params = {}) {
    const searchParams = new URLSearchParams(params);
    const response = await fetch(`${API_BASE}/exports/clearance?${searchParams}`, {
      headers: {
        'Accept': params.format === 'csv' ? 'text/csv' : 'application/json',
        ...this.authHeader()
      }
    });

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const error = new Error(data.error?.message || `HTTP ${response.status}`);
      error.code = data.error?.code || `HTTP_${response.status}`;
      error.status = response.status;
      throw error;
    }

    return response.blob();
  },

  /**
   * Export rejects report (returns blob for download)
   */
  async exportRejects(params = {}) {
    const searchParams = new URLSearchParams(params);
    const response = await fetch(`${API_BASE}/exports/rejects?${searchParams}`, {
      headers: {
        'Accept': params.format === 'csv' ? 'text/csv' : 'application/json',
        ...this.authHeader()
      }
    });

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const error = new Error(data.error?.message || `HTTP ${response.status}`);
      error.code = data.error?.code || `HTTP_${response.status}`;
      error.status = response.status;
      throw error;
    }

    return response.blob();
  },

  // ==================== Health ====================

  /**
   * Check API health
   */
  async health() {
    return this.request('/health');
  }
};

// Helper to trigger file download from blob
export function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

// Error code to human-readable message mapping
export const ERROR_MESSAGES = {
  UNAUTHORIZED: 'Your session has expired. Please log in again.',
  FORBIDDEN: 'You do not have permission to perform this action.',
  NOT_FOUND: 'The requested resource was not found.',
  STUDENT_NOT_FOUND: 'No student found with that ID.',
  HOLD_NOT_FOUND: 'No hold found with that ID.',
  DUPLICATE_HOLD: 'This hold already exists for the student.',
  ALREADY_RELEASED: 'This hold has already been released.',
  INVALID_STUDENT_ID: 'Student ID must be in format NNNN-NNNNN.',
  INVALID_HOLD_ID: 'Hold ID must be a whole number.',
  BAD_REQUEST: 'Invalid request. Please check your input.',
  BAD_JSON: 'Request body must be valid JSON.',
  UNKNOWN_FIELD: 'Unexpected field in request.',
  MISSING_FIELD: 'Required field is missing.',
  UNKNOWN_PARAM: 'Unexpected query parameter.',
  BAD_PARAM: 'Invalid parameter value.',
  TOO_LARGE: 'Request body is too large.',
  TOO_MANY_ATTEMPTS: 'Too many login attempts. Please try again later.',
  SYNC_IN_PROGRESS: 'Another Registrar sync is already running.',
  SYNC_NOT_CONFIGURED: 'The Hub is not configured to reach the Registrar.',
  UPSTREAM_UNAVAILABLE: 'The upstream service is unavailable. Please try again later.',
  UPSTREAM_ERROR: 'The upstream service returned an unexpected response.',
  DB_UNAVAILABLE: 'Database is not available.',
  CONNECTION_ERROR: 'Cannot connect to the Hub API.',
  INTERNAL: 'An internal server error occurred.'
};

export function getErrorMessage(error) {
  if (error.code && ERROR_MESSAGES[error.code]) {
    return ERROR_MESSAGES[error.code];
  }
  return error.message || 'An unexpected error occurred';
}