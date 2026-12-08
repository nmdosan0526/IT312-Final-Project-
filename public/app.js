/**
 * DNSC e-Clearance Hub — Main Application ("Canopy Ledger" UI)
 * Hash-based routing, state management, view controllers.
 * All server text is escaped before rendering (D100).
 */

import { api, getErrorMessage, downloadBlob } from './api.js';
import { toast } from './components/toast.js';
import { modal } from './components/modal.js';

// ==========================================================================
// State Management
// ==========================================================================

const USER_KEY = 'hub_user';

const state = {
  user: null,
  token: null,
  currentView: 'login',
  currentStudentId: null
};

// ==========================================================================
// DOM Elements
// ==========================================================================

const elements = {
  mainContent: document.getElementById('mainContent'),
  navLinks: document.getElementById('navLinks'),
  navUser: document.getElementById('navUser'),
  userInfo: document.getElementById('userInfo'),
  userAvatar: document.getElementById('userAvatar'),
  logoutBtn: document.getElementById('logoutBtn'),
  navHamburger: document.getElementById('navHamburger'),
  loaderOverlay: document.getElementById('loaderOverlay'),
  loaderText: document.getElementById('loaderText'),
  hubStatusDot: document.getElementById('hubStatusDot'),
  hubStatusText: document.getElementById('hubStatusText')
};

// ==========================================================================
// Helpers
// ==========================================================================

function escapeHtml(value) {
  const div = document.createElement('div');
  div.textContent = value ?? '';
  return div.innerHTML;
}

const ICONS = {
  clearance: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 12.5 11.2 14.7 15.5 9.5"/><path d="M12 3.5 5 6v5c0 4.6 3 7.8 7 9.5 4-1.7 7-4.9 7-9.5V6l-7-2.5Z"/></svg>',
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m20 20-4.8-4.8"/></svg>',
  holds: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="5" y="10.5" width="14" height="9.5" rx="2"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/></svg>',
  imports: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v10m0 0 4-4m-4 4-4-4"/><path d="M4 17v2a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-2"/></svg>',
  exports: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 14V4m0 0 4 4m-4-4L8 8"/><path d="M4 17v2a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 19v-2"/></svg>',
  deadline: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="4" y="5.5" width="16" height="15" rx="2"/><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/></svg>',
  sync: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 12a8 8 0 0 1-13.7 5.6L4 15.5M4 12a8 8 0 0 1 13.7-5.6L20 8.5"/><path d="M20 4v4.5h-4.5M4 20v-4.5h4.5"/></svg>'
};

function showLoader(text = 'Loading…') {
  elements.loaderText.textContent = text;
  elements.loaderOverlay.hidden = false;
}

function hideLoader() {
  elements.loaderOverlay.hidden = true;
}

async function refreshHubStatus() {
  if (!elements.hubStatusDot) return;
  try {
    await api.health();
    elements.hubStatusDot.className = 'status-dot ok';
    elements.hubStatusText.textContent = 'Hub online';
  } catch {
    elements.hubStatusDot.className = 'status-dot down';
    elements.hubStatusText.textContent = 'Hub unreachable';
  }
}

// ==========================================================================
// Navigation & Routing
// ==========================================================================

window.router = router;
window.hideLoader = hideLoader;

const routes = {
  login: { render: renderLogin, roles: [] },
  dashboard: { render: renderDashboard, roles: ['student', 'staff'] },
  search: { render: renderSearch, roles: ['staff'] },
  student: { render: renderStudentDetail, roles: ['staff'] },
  holds: { render: renderHolds, roles: ['staff'] },
  imports: { render: renderImports, roles: ['staff'] },
  exports: { render: renderExports, roles: ['staff'] },
  deadline: { render: renderDeadline, roles: ['student', 'staff'] },
  sync: { render: renderSync, roles: ['staff'] }
};

function parseHash() {
  const hash = location.hash.slice(1) || 'login';
  const [route, ...params] = hash.split('/');
  return { route, params };
}

function navigate(hash) {
  location.hash = hash;
}

function checkAuth(route) {
  const routeConfig = routes[route];
  if (!routeConfig) return false;
  if (routeConfig.roles.length === 0) return true;
  if (!state.user) return false;
  return routeConfig.roles.includes(state.user.role);
}

async function router() {
  const { route, params } = parseHash();

  if (!checkAuth(route)) {
    if (!state.user) {
      if (route !== 'login') { navigate('login'); return; }
    } else {
      navigate(state.user.role === 'staff' ? 'search' : 'dashboard');
      return;
    }
  }

  updateActiveNav({ route, params });
  elements.navLinks?.classList.remove('open');
  elements.navHamburger?.setAttribute('aria-expanded', 'false');

  const routeConfig = routes[route];
  if (routeConfig && routeConfig.render) {
    try {
      await routeConfig.render(...params);
    } catch (err) {
      console.error(`Error rendering ${route}:`, err);
      toast.error(getErrorMessage(err));
    }
  }
  hideLoader();
}

function updateActiveNav(activeRoute) {
  const links = elements.navLinks.querySelectorAll('.nav-link');
  links.forEach(link => {
    const href = link.getAttribute('href')?.slice(1) || '';
    const linkRoute = href.split('/')[0];
    link.classList.toggle('active', linkRoute === activeRoute.route);
  });
}

window.addEventListener('hashchange', router);

document.addEventListener('DOMContentLoaded', () => {
  const token = api.getToken();
  const savedUser = sessionStorage.getItem(USER_KEY);
  if (token && savedUser) {
    try {
      state.user = JSON.parse(savedUser);
      state.token = token;
      showUserNav();
    } catch {
      api.clearToken();
      sessionStorage.removeItem(USER_KEY);
    }
  } else if (token) {
    api.clearToken(); // token without a saved user cannot restore a role
  }

  refreshHubStatus();
  router();

  elements.logoutBtn.addEventListener('click', handleLogout);
  elements.navHamburger.addEventListener('click', toggleNav);
});

// ==========================================================================
// Auth Functions
// ==========================================================================

async function handleLogin(username, password) {
  showLoader('Signing in…');
  try {
    const data = await api.login(username, password);
    state.token = data.token;
    state.user = {
      username: username,
      role: data.role,
      studentId: data.role === 'student' ? username : null
    };
    sessionStorage.setItem(USER_KEY, JSON.stringify(state.user));
    showUserNav();
    refreshHubStatus();
    toast.success(`Welcome, ${username}!`);
    navigate(state.user.role === 'staff' ? 'search' : 'dashboard');
  } catch (err) {
    toast.error(getErrorMessage(err), 'Login Failed');
  } finally {
    hideLoader();
  }
}

async function handleLogout() {
  try {
    await api.logout();
  } finally {
    api.clearToken();
    sessionStorage.removeItem(USER_KEY);
    state.token = null;
    state.user = null;
    hideUserNav();
    toast.info('You have been logged out');
    navigate('login');
  }
}

function showUserNav() {
  if (!state.user) return;
  elements.navUser.hidden = false;
  elements.userInfo.textContent = `${state.user.username} · ${state.user.role}`;
  if (elements.userAvatar) {
    elements.userAvatar.textContent = (state.user.username || '?').charAt(0).toUpperCase();
  }
  buildNav();
}

function hideUserNav() {
  elements.navUser.hidden = true;
  elements.userInfo.textContent = '';
}

// ==========================================================================
// Navigation Building
// ==========================================================================

function buildNav() {
  if (!state.user) {
    elements.navLinks.innerHTML = '';
    return;
  }

  const navConfig = {
    student: [
      { route: 'dashboard', label: 'My Clearance', icon: ICONS.clearance },
      { route: 'deadline', label: 'Deadline', icon: ICONS.deadline }
    ],
    staff: [
      { route: 'search', label: 'Search Students', icon: ICONS.search },
      { route: 'holds', label: 'Holds', icon: ICONS.holds },
      { route: 'imports', label: 'Imports', icon: ICONS.imports },
      { route: 'exports', label: 'Exports', icon: ICONS.exports },
      { route: 'deadline', label: 'Deadline', icon: ICONS.deadline },
      { route: 'sync', label: 'Sync Registrar', icon: ICONS.sync }
    ]
  };

  const items = navConfig[state.user.role] || [];
  elements.navLinks.innerHTML = items.map(item => `
    <a href="#${item.route}" class="nav-link" data-route="${item.route}">
      ${item.icon}<span>${item.label}</span>
    </a>
  `).join('');
}

function toggleNav() {
  const isOpen = elements.navLinks.classList.toggle('open');
  elements.navHamburger.setAttribute('aria-expanded', String(isOpen));
}

// ==========================================================================
// View Renderers
// ==========================================================================

function clearContent() {
  elements.mainContent.innerHTML = '';
}

function setContent(html) {
  elements.mainContent.innerHTML = html;
}

function pageHeader(eyebrow, title, subtitle = '') {
  return `
    <div class="dashboard-header">
      <span class="eyebrow">${escapeHtml(eyebrow)}</span>
      <h1>${escapeHtml(title)}</h1>
      ${subtitle ? `<p class="dashboard-subtitle">${escapeHtml(subtitle)}</p>` : ''}
    </div>`;
}

// --- Login View ---
async function renderLogin() {
  clearContent();
  hideUserNav();
  buildNav();

  setContent(`
    <div class="login-view">
      <section class="login-hero" aria-label="About the Hub">
        <svg class="hero-seal" viewBox="0 0 100 100" fill="none" aria-hidden="true">
          <circle cx="50" cy="50" r="46" stroke="currentColor" stroke-width="1.4" stroke-dasharray="4 5"/>
          <circle cx="50" cy="50" r="34" stroke="currentColor" stroke-width="1"/>
          <path d="M50 22c7 9 7 16 0 23-7-7-7-14 0-23Z" fill="currentColor"/>
          <path d="M34 66l11 11L68 54" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
        <span class="eyebrow">DNSC · e-Clearance</span>
        <h1 class="login-headline">Every office.<br>One <em>clearance</em>.</h1>
        <p class="login-lede">Registrar, Library, and Accounting — gathered into a single ledger.
          Sign in to see exactly where you stand, what is outstanding, and what to settle next.</p>
        <div class="hero-journey">
          <div class="journey-step"><span class="step-office">Registrar</span><span class="step-note">Enrollment standing and student records.</span></div>
          <div class="journey-step"><span class="step-office">Library</span><span class="step-note">Borrowed books and library fines.</span></div>
          <div class="journey-step"><span class="step-office">Accounting</span><span class="step-note">Assessed fees and remaining balance.</span></div>
        </div>
      </section>

      <div class="card login-card">
        <div class="login-header">
          <h2 class="login-title">Welcome back</h2>
          <p class="login-subtitle">Sign in to access your clearance status</p>
        </div>
        <form class="login-form" id="loginForm">
          <div class="form-group">
            <label class="form-label" for="username">Username</label>
            <input type="text" class="form-input" id="username" name="username" required autocomplete="username" placeholder="staff1 or your student ID">
          </div>
          <div class="form-group">
            <label class="form-label" for="password">Password</label>
            <input type="password" class="form-input" id="password" name="password" required autocomplete="current-password" placeholder="••••••••">
          </div>
          <button type="submit" class="btn btn-primary">Sign In</button>
        </form>
        <div class="login-footer">
          <p>Students sign in with their student ID. Staff use their issued account.</p>
        </div>
      </div>
    </div>
  `);

  document.getElementById('loginForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const form = e.target;
    const username = form.username.value.trim();
    const password = form.password.value;
    if (username && password) {
      handleLogin(username, password);
    }
  });

  document.getElementById('username')?.focus();
}

// --- Dashboard (Student) ---
async function renderDashboard() {
  if (!state.user) return;
  buildNav();

  if (state.user.role === 'student') {
    await renderStudentClearance(state.user.username);
  } else {
    navigate('search');
  }
}

async function renderStudentClearance(studentId) {
  showLoader('Loading clearance…');
  try {
    const data = await api.getClearance(studentId);
    hideLoader();
    renderClearanceView(data, true);
  } catch (err) {
    hideLoader();
    toast.error(getErrorMessage(err));
    setContent(`<div class="empty-state"><span class="empty-title">Clearance unavailable</span>Failed to load your clearance. Please try again in a moment.</div>`);
  }
}

function verdictRing(data) {
  const offices = ['registrar', 'library', 'accounting'];
  const cleared = offices.filter(o => data.offices?.[o]?.status === 'CLEARED').length;
  const circumference = 2 * Math.PI * 40;
  const offset = circumference * (1 - cleared / offices.length);
  return `
    <div class="verdict-ring" role="img" aria-label="${cleared} of 3 offices cleared">
      <svg viewBox="0 0 92 92">
        <circle class="ring-track" cx="46" cy="46" r="40" fill="none" stroke-width="7"/>
        <circle class="ring-fill" cx="46" cy="46" r="40" fill="none" stroke-width="7"
          stroke-linecap="round" stroke-dasharray="${circumference.toFixed(1)}"
          stroke-dashoffset="${offset.toFixed(1)}"/>
      </svg>
      <span class="verdict-ring-label">${cleared}/3</span>
    </div>`;
}

function officeStamp(status) {
  const map = { CLEARED: 'stamp-cleared', HOLD: 'stamp-hold' };
  return `<span class="stamp ${map[status] || 'stamp-pending'}">${escapeHtml(status)}</span>`;
}

function money(amount) {
  if (amount === undefined || amount === null || amount === '') return '₱0.00';
  const text = String(amount);
  return text.startsWith('₱') ? text : `₱${text}`;
}

function officeCards(data) {
  return ['registrar', 'library', 'accounting'].map(office => {
    const o = data.offices?.[office];
    if (!o) return '';
    return `
      <div class="office-card">
        <div class="office-header">
          <h3 class="office-name">${office.charAt(0).toUpperCase() + office.slice(1)}</h3>
          ${officeStamp(o.status)}
        </div>
        <div class="office-status">
          <span class="office-reason">${escapeHtml(o.reason || 'No reason provided')}</span>
        </div>
        <div class="office-details">
          ${office === 'library' && o.unreturned_books !== undefined ? `
            <div class="office-detail"><span class="office-detail-label">Unreturned Books</span><span class="office-detail-value">${escapeHtml(o.unreturned_books)}</span></div>
            <div class="office-detail"><span class="office-detail-label">Fines</span><span class="office-detail-value">${escapeHtml(money(o.amount))}</span></div>
          ` : ''}
          ${office === 'accounting' && o.amount !== undefined ? `
            <div class="office-detail"><span class="office-detail-label">Balance</span><span class="office-detail-value">${escapeHtml(money(o.amount))}</span></div>
          ` : ''}
          ${o.last_date ? `
            <div class="office-detail"><span class="office-detail-label">Last Date</span><span class="office-detail-value">${escapeHtml(o.last_date)}</span></div>
          ` : ''}
        </div>
      </div>`;
  }).join('');
}

function studentInfoCard(data, masked) {
  return `
    <div class="card student-info-card">
      <div class="card-header"><h2 class="card-title">Student Information</h2></div>
      <div class="student-info-grid">
        <div class="student-info-item"><span class="student-info-label">Student ID</span><span class="student-info-value code">${escapeHtml(masked ? maskStudentId(data.student_id) : data.student_id)}</span></div>
        <div class="student-info-item"><span class="student-info-label">Name</span><span class="student-info-value">${escapeHtml(data.name || '—')}</span></div>
        <div class="student-info-item"><span class="student-info-label">Program</span><span class="student-info-value">${escapeHtml(data.program_code || '—')}</span></div>
        <div class="student-info-item"><span class="student-info-label">Year Level</span><span class="student-info-value">${escapeHtml(data.year_level ?? '—')}</span></div>
        <div class="student-info-item"><span class="student-info-label">Status</span><span class="student-info-value"><span class="badge badge-info">${escapeHtml(data.student_status || '—')}</span></span></div>
      </div>
    </div>`;
}

function outstandingSection(data) {
  if (!data.outstanding || data.outstanding.length === 0) {
    return `<div class="empty-state"><span class="empty-title">All clear</span>Nothing outstanding. Every office has signed off.</div>`;
  }
  return `
    <div class="card outstanding-section">
      <div class="card-header"><h2 class="card-title outstanding-title">Outstanding Items</h2></div>
      <div class="outstanding-list">
        ${data.outstanding.map(item => `
          <div class="outstanding-item">
            <span class="outstanding-type">${escapeHtml(String(item.type || '').replaceAll('_', ' '))}</span>
            <div class="outstanding-detail">
              <div>${escapeHtml(item.detail || '')}</div>
              <div class="outstanding-office">${escapeHtml(item.office || '')}${item.hold_id ? ` · Hold ID: ${escapeHtml(item.hold_id)} · ${escapeHtml(formatDate(item.placed_at))}` : ''}</div>
            </div>
          </div>`).join('')}
      </div>
    </div>`;
}

function renderClearanceView(data, isOwn = false) {
  const overallClass = `overall-${String(data.overall).toLowerCase()}`;
  setContent(`
    <div class="verdict-banner">
      ${verdictRing(data)}
      <div class="verdict-text">
        <span class="eyebrow">${isOwn ? 'My clearance' : 'Clearance status'}</span>
        <h1>${escapeHtml(data.name || 'Clearance Status')}</h1>
        <p>${escapeHtml(data.reason || '')}</p>
        <p><span class="badge ${overallClass}">${escapeHtml(String(data.overall).replaceAll('_', ' '))}</span></p>
      </div>
    </div>
    <div class="clearance-overview">
      ${studentInfoCard(data, isOwn)}
      <div class="office-cards">${officeCards(data)}</div>
      ${outstandingSection(data)}
    </div>
  `);
}

// --- Search Students (Staff) ---
async function renderSearch() {
  if (!state.user || state.user.role !== 'staff') return;
  buildNav();

  setContent(`
    ${pageHeader('Staff · Lookup', 'Search Students', 'Enter a student ID to view their full clearance across all three offices.')}
    <form class="search-form" id="searchForm" role="search">
      <input type="text" class="form-input search-input" id="searchInput" placeholder="Student ID — e.g. 2025-12345" required pattern="[0-9]{4}-[0-9]{5}" aria-label="Student ID">
      <button type="submit" class="btn btn-primary">Search</button>
    </form>
    <div class="search-results" id="searchResults"></div>
  `);

  document.getElementById('searchForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = document.getElementById('searchInput');
    const studentId = input.value.trim().toUpperCase();
    if (!studentId) return;

    const resultsEl = document.getElementById('searchResults');
    resultsEl.innerHTML = '<p class="text-muted">Searching…</p>';

    try {
      const data = await api.getClearance(studentId);
      resultsEl.innerHTML = `
        <div class="card">
          <div class="card-header"><h2 class="card-title">Result</h2></div>
          <div class="table-wrapper">
            <table class="table">
              <thead><tr><th>Student ID</th><th>Name</th><th>Program</th><th>Year</th><th>Status</th><th>Overall</th><th>Actions</th></tr></thead>
              <tbody>
                <tr>
                  <td class="code">${escapeHtml(maskStudentId(data.student_id))}</td>
                  <td>${escapeHtml(data.name || '—')}</td>
                  <td>${escapeHtml(data.program_code || '—')}</td>
                  <td>${escapeHtml(data.year_level ?? '—')}</td>
                  <td><span class="badge badge-info">${escapeHtml(data.student_status || '—')}</span></td>
                  <td><span class="badge badge-${getOverallBadgeClass(data.overall)}">${escapeHtml(String(data.overall).replaceAll('_', ' '))}</span></td>
                  <td><button class="btn btn-sm btn-primary" data-view-student="${escapeHtml(data.student_id)}">View</button></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>`;
      resultsEl.querySelector('[data-view-student]')?.addEventListener('click', (ev) => {
        navigate(`student/${ev.currentTarget.dataset.viewStudent}`);
      });
    } catch (err) {
      if (err.status === 404) {
        resultsEl.innerHTML = '<div class="empty-state"><span class="empty-title">No match</span>No student found with that ID.</div>';
      } else {
        resultsEl.innerHTML = `<div class="empty-state"><span class="empty-title">Search failed</span>${escapeHtml(getErrorMessage(err))}</div>`;
      }
    }
  });

  document.getElementById('searchInput')?.focus();
}

// --- Student Detail (Staff) ---
async function renderStudentDetail(studentId) {
  if (!state.user || state.user.role !== 'staff') return;
  buildNav();
  state.currentStudentId = studentId;

  showLoader('Loading student…');
  try {
    const data = await api.getClearance(studentId);
    hideLoader();
    renderStudentDetailView(data);
  } catch (err) {
    hideLoader();
    toast.error(getErrorMessage(err));
    navigate('search');
  }
}

function renderStudentDetailView(data) {
  const overallClass = `overall-${String(data.overall).toLowerCase()}`;
  setContent(`
    <div class="student-detail-header">
      <a href="#search" class="student-detail-back">← Back to Search</a>
      <div class="verdict-banner" style="margin-bottom:0;">
        ${verdictRing(data)}
        <div class="verdict-text">
          <span class="eyebrow">Student record</span>
          <h1>${escapeHtml(data.name || 'Student')}</h1>
          <p><span class="badge ${overallClass}">${escapeHtml(String(data.overall).replaceAll('_', ' '))}</span></p>
        </div>
      </div>
    </div>
    <div class="clearance-overview">
      ${studentInfoCard(data, false)}
      <div class="office-cards">${officeCards(data)}</div>
      ${outstandingSection(data)}
      ${holdsPanel(data)}
    </div>
  `);
  wireHoldsPanel(data);
}

function holdsPanel(data) {
  return `
    <div class="card holds-panel" id="holdsPanel">
      <div class="card-header"><h2 class="card-title">Holds Management</h2></div>
      <div>${renderHoldsList(data)}</div>
      <form id="addHoldForm" class="hold-form-grid">
        <div class="form-group">
          <label class="form-label" for="holdOffice">Office</label>
          <select class="form-input" id="holdOffice" name="office" required>
            <option value="registrar">Registrar</option>
            <option value="library">Library</option>
            <option value="accounting">Accounting</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label" for="holdReason">Reason (3–200 characters)</label>
          <input type="text" class="form-input" id="holdReason" name="reason" required minlength="3" maxlength="200" placeholder="e.g. Unreturned book — call number QA76">
        </div>
        <button type="submit" class="btn btn-primary">Place Hold</button>
      </form>
    </div>`;
}

function renderHoldsList(data) {
  const holds = (data.outstanding || []).filter(item => item.type === 'manual_hold' || item.type === 'imported');
  if (holds.length === 0) {
    return '<p class="text-muted">No active holds for this student.</p>';
  }
  return `
    <div class="table-wrapper">
      <table class="table">
        <thead><tr><th>Hold ID</th><th>Office</th><th>Type</th><th>Reason</th><th>Placed</th><th>Actions</th></tr></thead>
        <tbody>
          ${holds.map(item => `
            <tr>
              <td class="code">${escapeHtml(item.hold_id || 'N/A')}</td>
              <td>${escapeHtml(item.office || '—')}</td>
              <td><span class="outstanding-type">${escapeHtml(String(item.type || '').replaceAll('_', ' '))}</span></td>
              <td>${escapeHtml(item.detail || '')}</td>
              <td>${item.placed_at ? escapeHtml(formatDate(item.placed_at)) : 'N/A'}</td>
              <td>${item.hold_id ? `<button class="btn btn-sm btn-danger release-hold-btn" data-hold-id="${escapeHtml(item.hold_id)}">Release</button>` : ''}</td>
            </tr>`).join('')}
        </tbody>
      </table>
    </div>`;
}

function wireHoldsPanel(data) {
  document.getElementById('addHoldForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target;
    const office = form.office.value;
    const reason = form.reason.value.trim();
    if (reason.length < 3 || reason.length > 200) {
      toast.warning('Hold reason must be 3–200 characters.');
      return;
    }
    const submitBtn = form.querySelector('button[type="submit"]');
    submitBtn.disabled = true;
    try {
      await api.addHold(data.student_id, office, reason);
      toast.success('Hold placed.');
      await renderStudentDetail(data.student_id);
    } catch (err) {
      toast.error(getErrorMessage(err));
    } finally {
      submitBtn.disabled = false;
    }
  });

  document.querySelectorAll('.release-hold-btn').forEach(btn => {
    btn.addEventListener('click', async () => {
      const holdId = btn.dataset.holdId;
      const confirmed = await modal.confirm({
        title: 'Release hold?',
        message: `Release hold #${holdId} for this student? This cannot be undone.`,
        confirmText: 'Release Hold',
        variant: 'danger'
      });
      if (!confirmed) return;
      btn.disabled = true;
      try {
        await api.releaseHold(holdId);
        toast.success('Hold released.');
        await renderStudentDetail(data.student_id);
      } catch (err) {
        toast.error(getErrorMessage(err));
        btn.disabled = false;
      }
    });
  });
}

// --- Holds Management (Staff landing) ---
async function renderHolds() {
  if (!state.user || state.user.role !== 'staff') return;
  buildNav();

  setContent(`
    ${pageHeader('Staff · Holds', 'Holds Management', 'Holds live on each student record. Enter a student ID to open their record and place or release holds there.')}
    <form class="search-form" id="holdsJumpForm" role="search">
      <input type="text" class="form-input search-input" id="holdsJumpInput" placeholder="Student ID — e.g. 2025-12345" required pattern="[0-9]{4}-[0-9]{5}" aria-label="Student ID">
      <button type="submit" class="btn btn-primary">Open Student Record</button>
    </form>
    <div class="empty-state"><span class="empty-title">How holds work</span>Placing a hold blocks clearance for that office until staff release it. Reasons are shown to the student exactly as written — keep them short, factual, and kind.</div>
  `);

  document.getElementById('holdsJumpForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const studentId = document.getElementById('holdsJumpInput').value.trim().toUpperCase();
    if (studentId) navigate(`student/${studentId}`);
  });
  document.getElementById('holdsJumpInput')?.focus();
}

// --- Imports (Staff) ---
async function renderImports() {
  if (!state.user || state.user.role !== 'staff') return;
  buildNav();

  showLoader('Loading imports…');
  try {
    const data = await api.getImports(20);
    hideLoader();
    renderImportsView(data);
  } catch (err) {
    hideLoader();
    toast.error(getErrorMessage(err));
    setContent('<div class="empty-state"><span class="empty-title">Imports unavailable</span>Failed to load import runs.</div>');
  }
}

function renderImportsView(data) {
  const runs = data.imports || [];
  const accepted = runs.reduce((sum, r) => sum + (r.records_accepted || 0), 0);
  const rejected = runs.reduce((sum, r) => sum + (r.records_rejected || 0), 0);

  setContent(`
    <div class="imports-header">
      <div>
        <span class="eyebrow">Staff · Data pipeline</span>
        <h1>Import Runs</h1>
      </div>
      <div class="imports-controls">
        <div>
          <label class="form-label" for="importsLimit">Limit</label>
          <select class="form-input" id="importsLimit">
            <option value="10">10</option>
            <option value="20" selected>20</option>
            <option value="50">50</option>
            <option value="100">100</option>
          </select>
        </div>
        <button class="btn btn-secondary" id="refreshImports" type="button">Refresh</button>
      </div>
    </div>

    <div class="stats-strip">
      <div class="stat-card"><span class="stat-value">${escapeHtml(data.count ?? runs.length)}</span><span class="stat-label">Runs shown</span></div>
      <div class="stat-card"><span class="stat-value">${escapeHtml(accepted)}</span><span class="stat-label">Accepted records</span></div>
      <div class="stat-card"><span class="stat-value">${escapeHtml(rejected)}</span><span class="stat-label">Rejected records</span></div>
    </div>

    <div class="table-wrapper">
      <table class="table imports-table">
        <thead>
          <tr><th>Run ID</th><th>Source</th><th>File</th><th>Status</th><th>Started</th><th>Finished</th><th>Accepted / Rejected</th><th>Total</th></tr>
        </thead>
        <tbody>
          ${runs.map(run => {
            const total = run.records_total || 0;
            const pct = total > 0 ? Math.round(((run.records_accepted || 0) / total) * 100) : 0;
            return `<tr>
              <td class="code">#${escapeHtml(run.id)}</td>
              <td>${escapeHtml(run.source || '—')}</td>
              <td class="code">${escapeHtml(run.file_name || '—')}</td>
              <td><span class="badge badge-${getStatusBadgeClass(run.status)}">${escapeHtml(run.status || '—')}</span></td>
              <td>${escapeHtml(formatDate(run.started_at))}</td>
              <td>${run.finished_at ? escapeHtml(formatDate(run.finished_at)) : '—'}</td>
              <td><div class="run-bar" title="${escapeHtml(run.records_accepted ?? 0)} accepted, ${escapeHtml(run.records_rejected ?? 0)} rejected"><span class="accepted" style="width:${pct}%"></span></div></td>
              <td>${escapeHtml(total)}</td>
            </tr>`;
          }).join('') || '<tr><td colspan="8" class="text-center text-muted">No import runs found</td></tr>'}
        </tbody>
      </table>
    </div>
  `);

  const reload = async () => {
    const limit = parseInt(document.getElementById('importsLimit').value, 10);
    showLoader('Loading…');
    try {
      const fresh = await api.getImports(limit);
      hideLoader();
      renderImportsView(fresh);
      document.getElementById('importsLimit').value = String(limit);
    } catch (err) {
      hideLoader();
      toast.error(getErrorMessage(err));
    }
  };

  document.getElementById('importsLimit')?.addEventListener('change', reload);
  document.getElementById('refreshImports')?.addEventListener('click', reload);
}

// --- Exports (Staff) ---
async function renderExports() {
  if (!state.user || state.user.role !== 'staff') return;
  buildNav();

  setContent(`
    ${pageHeader('Staff · Reports', 'Export Reports', 'Downloads are generated by the Hub with student IDs masked. Choose a format, then download.')}
    <div class="exports-grid">
      <div class="card export-card">
        <h2 class="export-card-title">Clearance Report</h2>
        <p class="export-card-desc">Clearance status for all students, with optional overall and program filters.</p>
        <form class="export-form" id="exportClearanceForm">
          <div class="form-group">
            <label class="form-label" for="clearanceFormat">Format</label>
            <select class="form-input" id="clearanceFormat" name="format">
              <option value="json">JSON</option>
              <option value="csv">CSV</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label" for="clearanceOverall">Overall Status</label>
            <select class="form-input" id="clearanceOverall" name="overall">
              <option value="">All</option>
              <option value="CLEARED">CLEARED</option>
              <option value="HOLD">HOLD</option>
              <option value="PENDING">PENDING</option>
              <option value="NOT_APPLICABLE_LOA">NOT_APPLICABLE_LOA</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label" for="clearanceProgram">Program</label>
            <select class="form-input" id="clearanceProgram" name="program">
              <option value="">All</option>
              <option value="AGRI">AGRI</option>
              <option value="CRIM">CRIM</option>
              <option value="EDMATH">EDMATH</option>
              <option value="IS">IS</option>
              <option value="IT">IT</option>
            </select>
          </div>
          <button type="submit" class="btn btn-primary">Download Clearance Report</button>
        </form>
      </div>

      <div class="card export-card">
        <h2 class="export-card-title">Reject Log</h2>
        <p class="export-card-desc">Rejected records from the most recent import runs, with masked raw records.</p>
        <form class="export-form" id="exportRejectsForm">
          <div class="form-group">
            <label class="form-label" for="rejectsFormat">Format</label>
            <select class="form-input" id="rejectsFormat" name="format">
              <option value="json">JSON</option>
              <option value="csv">CSV</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label" for="rejectsRuns">Number of Runs</label>
            <input type="number" class="form-input" id="rejectsRuns" name="runs" value="20" min="1" max="100">
          </div>
          <button type="submit" class="btn btn-primary">Download Reject Report</button>
        </form>
      </div>
    </div>
  `);

  document.getElementById('exportClearanceForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target;
    const submitBtn = form.querySelector('button[type="submit"]');
    submitBtn.disabled = true;
    submitBtn.textContent = 'Generating…';
    const params = {
      format: form.format.value,
      overall: form.overall.value || undefined,
      program: form.program.value || undefined
    };
    try {
      const blob = await api.exportClearance(params);
      downloadBlob(blob, `clearance_${new Date().toISOString().split('T')[0]}.${params.format}`);
      toast.success('Export downloaded');
    } catch (err) {
      toast.error(getErrorMessage(err));
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Download Clearance Report';
    }
  });

  document.getElementById('exportRejectsForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target;
    const submitBtn = form.querySelector('button[type="submit"]');
    submitBtn.disabled = true;
    submitBtn.textContent = 'Generating…';
    const params = {
      format: form.format.value,
      runs: parseInt(form.runs.value, 10) || 20
    };
    try {
      const blob = await api.exportRejects(params);
      downloadBlob(blob, `rejects_${new Date().toISOString().split('T')[0]}.${params.format}`);
      toast.success('Export downloaded');
    } catch (err) {
      toast.error(getErrorMessage(err));
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Download Reject Report';
    }
  });
}

// --- Deadline Calculator ---
async function renderDeadline() {
  if (!state.user) return;
  buildNav();

  setContent(`
    ${pageHeader('Working days', 'Deadline Calculator', 'Adds working days to a start date, skipping weekends and Philippine holidays. The start day itself is not counted.')}
    <form class="deadline-form" id="deadlineForm">
      <div class="form-group" style="flex:1; min-width:200px;">
        <label class="form-label" for="deadlineStart">Start Date</label>
        <input type="date" class="form-input" id="deadlineStart" name="start" required>
      </div>
      <div class="form-group" style="flex:1; min-width:150px;">
        <label class="form-label" for="deadlineDays">Working Days</label>
        <input type="number" class="form-input" id="deadlineDays" name="days" value="3" min="0" max="366" required>
      </div>
      <button type="submit" class="btn btn-primary">Calculate</button>
    </form>
    <div class="deadline-result" id="deadlineResult"></div>
  `);

  document.getElementById('deadlineStart').value = new Date().toISOString().split('T')[0];

  document.getElementById('deadlineForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target;
    const start = form.start.value;
    const days = parseInt(form.days.value, 10);
    if (!start || isNaN(days)) return;

    const submitBtn = form.querySelector('button[type="submit"]');
    submitBtn.disabled = true;
    submitBtn.textContent = 'Calculating…';
    try {
      const data = await api.getDeadline(start, days);
      renderDeadlineResult(data);
    } catch (err) {
      toast.error(getErrorMessage(err));
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Calculate';
    }
  });
}

function renderDeadlineResult(data) {
  const resultEl = document.getElementById('deadlineResult');
  const days = data.working_days ?? data.days ?? '—';
  resultEl.classList.add('visible');
  resultEl.innerHTML = `
    <div class="deadline-result-card">
      <div class="deadline-main">
        <div><div class="deadline-label">Start Date</div><div class="code">${escapeHtml(data.start || '—')}</div></div>
        <div><div class="deadline-label">Working Days</div><div class="code">${escapeHtml(days)}</div></div>
        <div><div class="deadline-label">Deadline</div><div class="deadline-value">${escapeHtml(data.deadline || '—')}</div></div>
      </div>
      ${data.skipped && data.skipped.length > 0 ? `
        <div class="deadline-skipped">
          <div class="deadline-skipped-title">Skipped Days</div>
          <div class="deadline-skipped-list">
            ${data.skipped.map(s => `
              <div class="deadline-skipped-item">
                <span class="deadline-skipped-date">${escapeHtml(s.date || '')}</span>
                <span class="deadline-skipped-reason">${escapeHtml(s.reason || '')}</span>
              </div>`).join('')}
          </div>
        </div>` : ''}
      ${data.data_sources && data.data_sources.length > 0 ? `
        <div class="deadline-warnings">
          <div class="deadline-skipped-title">Data Sources</div>
          <div class="text-secondary">${escapeHtml(data.data_sources.join(', '))}</div>
        </div>` : ''}
      ${data.warnings && data.warnings.length > 0 ? `
        <div class="deadline-warnings">
          <div class="deadline-skipped-title">Warnings</div>
          <div class="text-secondary">${data.warnings.map(w => escapeHtml(w)).join('<br>')}</div>
        </div>` : ''}
    </div>`;
}

// --- Sync Registrar ---
async function renderSync() {
  if (!state.user || state.user.role !== 'staff') return;
  buildNav();

  setContent(`
    ${pageHeader('Staff · Registrar', 'Sync Registrar', 'Fetch the latest student masterlist from the Registrar API and update the local database.')}
    <div class="card sync-card">
      <p class="text-secondary mb-lg">One sync at a time — if another sync is already running, the Hub will ask you to wait. This usually takes a few seconds.</p>
      <button class="btn btn-primary sync-button" id="syncBtn" type="button">Trigger Registrar Sync</button>
      <div class="sync-result" id="syncResult"></div>
    </div>
  `);

  document.getElementById('syncBtn')?.addEventListener('click', async () => {
    const btn = document.getElementById('syncBtn');
    const resultEl = document.getElementById('syncResult');

    btn.disabled = true;
    btn.textContent = 'Syncing…';
    resultEl.classList.remove('visible');
    resultEl.innerHTML = '';

    try {
      const data = await api.syncRegistrar();
      resultEl.classList.add('visible');
      resultEl.innerHTML = `
        <h3 style="margin:0 0 var(--space-md); color: var(--color-success); font-family: var(--font-display);">Sync Complete</h3>
        <div class="sync-result-grid">
          <div class="sync-result-item"><span class="sync-result-label">Total Students</span><span class="sync-result-value">${escapeHtml(data.total ?? '—')}</span></div>
          <div class="sync-result-item"><span class="sync-result-label">Accepted</span><span class="sync-result-value" style="color: var(--color-success);">${escapeHtml(data.accepted ?? '—')}</span></div>
          <div class="sync-result-item"><span class="sync-result-label">Rejected</span><span class="sync-result-value" style="color: var(--color-danger);">${escapeHtml(data.rejected ?? '—')}</span></div>
          <div class="sync-result-item"><span class="sync-result-label">On Leave (LOA)</span><span class="sync-result-value" style="color: var(--color-warning);">${escapeHtml(data.loa ?? '—')}</span></div>
          <div class="sync-result-item"><span class="sync-result-label">Import Run ID</span><span class="sync-result-value code">#${escapeHtml(data.run_id ?? '—')}</span></div>
        </div>`;
      toast.success('Registrar sync completed');
    } catch (err) {
      resultEl.classList.add('visible');
      resultEl.innerHTML = `
        <h3 style="margin:0 0 var(--space-md); color: var(--color-danger); font-family: var(--font-display);">Sync Failed</h3>
        <p class="text-secondary">${escapeHtml(getErrorMessage(err))}</p>`;
      toast.error(getErrorMessage(err));
    } finally {
      btn.disabled = false;
      btn.textContent = 'Trigger Registrar Sync';
    }
  });
}

// ==========================================================================
// Helper Functions
// ==========================================================================

function maskStudentId(id) {
  if (!id) return '';
  const match = String(id).match(/^(\d{4})-(\d{5})$/);
  if (match) {
    return `${match[1]}-***${match[2].slice(-2)}`;
  }
  return '*'.repeat(Math.max(0, String(id).length - 2)) + String(id).slice(-2);
}

function getOverallBadgeClass(overall) {
  switch (overall) {
    case 'CLEARED': return 'success';
    case 'HOLD': return 'danger';
    case 'PENDING': return 'warning';
    case 'NOT_APPLICABLE_LOA': return 'muted';
    default: return 'muted';
  }
}

function getStatusBadgeClass(status) {
  switch (status) {
    case 'SUCCESS': return 'success';
    case 'REJECTED_FILE': return 'danger';
    case 'ERROR': return 'danger';
    case 'RUNNING': return 'info';
    default: return 'muted';
  }
}

function formatDate(isoString) {
  if (!isoString) return '—';
  try {
    const date = new Date(isoString);
    return date.toLocaleString('en-PH', {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      timeZone: 'UTC'
    }) + ' UTC';
  } catch {
    return isoString;
  }
}

window.navigate = navigate;
