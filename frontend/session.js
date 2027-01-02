// Remove credentials left by older clients. Only preferences and the tab's
// terms reminder persist in Web Storage.
for (const key of ['mm_token', 'mm_admin_token', 'mm_student', 'mm_session_id', 'mm_terms_date']) {
  localStorage.removeItem(key);
  sessionStorage.removeItem(key);
}
localStorage.removeItem('mm_terms_accepted');

const adminPage = location.pathname === '/app/admin.html';
const loginPage = adminPage ? '/app/admin.html' : '/app/login.html';
const prefix = adminPage ? '/admin' : '/auth';
const logoutKey = adminPage ? 'mm_admin_logout' : 'mm_student_logout';
const sameOrigin = {credentials: 'same-origin', mode: 'same-origin', redirect: 'error', cache: 'no-store'};
const lifetime = new AbortController();
const sessionEnded = () => lifetime.signal.aborted;
let channel;
let sessionProof;
let anonymousProof;
let clearPrivateState;
let expiryTimer;

function listenForLogout() {
  if (channel || sessionEnded()) return;
  try {
    channel = new BroadcastChannel(logoutKey);
    channel.onmessage = event => {
      if (event.data === 'logout') finishSession(false);
    };
  } catch {
    // The storage listener below also works without BroadcastChannel.
  }
}

window.addEventListener('storage', event => {
  if (event.key === logoutKey && event.newValue === 'logout') finishSession(false);
});

function notifyLogout() {
  if (channel) {
    try {
      channel.postMessage('logout');
      return;
    } catch { /* Fall back if messaging is disabled. */ }
  }
  try {
    // A fixed pulse, removed immediately. Never send credentials or profile data.
    localStorage.setItem(logoutKey, 'logout');
    localStorage.removeItem(logoutKey);
  } catch { /* Other tabs still check the session on focus and during use. */ }
}

function conceal() {
  document.documentElement.style.visibility = 'hidden';
}

function clearFields() {
  document.querySelectorAll('input, textarea').forEach(field => { field.value = ''; });
}

// Ending a session permanently invalidates this document, even if navigation
// stalls or a fetch has already delivered its headers.
function finishSession(notify) {
  if (sessionEnded()) return;
  conceal();
  lifetime.abort();
  clearInterval(expiryTimer);
  sessionProof = anonymousProof = null;
  clearFields();
  document.body.replaceChildren();
  if (notify) notifyLogout();
  channel?.close();
  try {
    clearPrivateState();
    if (!adminPage) sessionStorage.removeItem('mm_terms_accepted');
  } finally {
    location.replace(loginPage);
  }
}

function sessionTimeout(callback, ms) {
  if (sessionEnded()) return;
  const cancel = () => clearTimeout(timer);
  const timer = setTimeout(() => {
    lifetime.signal.removeEventListener('abort', cancel);
    if (!sessionEnded()) callback();
  }, ms);
  lifetime.signal.addEventListener('abort', cancel, {once: true});
}

async function requestJson(path, options = {}) {
  const signal = options.signal ? AbortSignal.any([lifetime.signal, options.signal]) : lifetime.signal;
  signal.throwIfAborted();
  const res = await fetch(path, {...options, ...sameOrigin, signal});
  signal.throwIfAborted();
  const data = await res.json();
  signal.throwIfAborted();
  return {ok: res.ok, status: res.status, proof: res.headers.get('X-CSRF-Token'), data};
}

async function getCsrf(signal) {
  const {ok, data} = await requestJson(prefix + '/csrf', {signal});
  if (!ok || !data.csrf_token) throw new Error('Cannot check this session.');
  return data.csrf_token;
}

async function sessionFetch(path, options = {}) {
  const headers = new Headers(options.headers);
  if (!['GET', 'HEAD'].includes((options.method || 'GET').toUpperCase())) {
    // Share the bootstrap request between simultaneous form checks.
    if (!sessionProof && !anonymousProof) anonymousProof = getCsrf(options.signal);
    try {
      headers.set('X-CSRF-Token', sessionProof || await anonymousProof);
    } catch (error) {
      anonymousProof = null;
      throw error;
    }
  }
  const res = await requestJson(path, {...options, headers});
  if (res.status === 401 || res.status === 403) {
    anonymousProof = null;
    if (sessionProof && res.status === 401) finishSession(true);
  }
  if (res.ok && res.proof) {
    if (sessionProof && sessionProof !== res.proof) finishSession(false);
    lifetime.signal.throwIfAborted();
    sessionProof = res.proof;
    anonymousProof = null;
  }
  return res;
}

// A hidden or cached document must never reveal the previous user's screen
// while waiting for the server. The proof stays stable only for this session.
function watchSession(onVerified, onClear) {
  clearPrivateState = onClear;
  let revision = 0;
  let checking = false;

  function suspend() {
    conceal();
    revision++;
    checking = false;
  }

  async function verify(mask = true) {
    if (sessionEnded() || document.hidden) return;
    if (mask) conceal();
    if (checking) return;
    checking = true;
    const current = revision;
    const previous = sessionProof;
    let result;
    try {
      result = await requestJson(prefix + '/verify', {signal: AbortSignal.timeout(10000)});
    } catch {
      // A network error must not reveal cached content.
    }
    if (current !== revision || sessionEnded()) return;
    checking = false;
    if (previous === sessionProof) {
      if (result?.ok && result.data.valid && result.proof) {
        if (previous && previous !== result.proof) return finishSession(false);
        sessionProof = result.proof;
        if (!previous) onVerified(result.data);
      } else if (previous || location.pathname !== loginPage) {
        return finishSession(Boolean(previous && result?.status === 401));
      }
    }
    if (!document.hidden && !sessionEnded()) document.documentElement.style.visibility = '';
  }

  listenForLogout();
  document.addEventListener('visibilitychange', () => document.hidden ? suspend() : verify());
  window.addEventListener('focus', () => verify());
  window.addEventListener('pagehide', () => {
    suspend();
    clearFields();
    channel?.close();
    channel = null;
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) {
      listenForLogout();
      verify();
    }
  });
  // Catch expiry in an idle foreground tab, even without user requests.
  expiryTimer = setInterval(() => {
    if (sessionProof) verify(false);
  }, 60000);
  verify();
}

async function studentFetch(path, options = {}) {
  const res = await sessionFetch(path, options);
  if (res.status === 401 || res.status === 403) finishSession(res.status === 401);
  if (!res.ok) throw new Error('Request unavailable.');
  return res.data;
}

async function logoutSession() {
  try {
    const res = await sessionFetch(prefix + '/logout', {method: 'POST', signal: AbortSignal.timeout(5000)});
    if ((res.ok && res.data.success) || res.status === 401) {
      finishSession(true);
      return true;
    }
  } catch {
    // The server must clear the HttpOnly cookie.
  }
  if (!sessionEnded()) alert('Sign-out could not be confirmed. Reload and try again before leaving this device.');
  return false;
}
