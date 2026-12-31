// Load on all three pages to discard persistent credentials from older versions.
const studentKeys = ['mm_token', 'mm_student', 'mm_session_id', 'mm_terms_accepted', 'mm_terms_date'];
for (const key of [...studentKeys, 'mm_admin_token']) localStorage.removeItem(key);

function clearStudent() {
  for (const key of studentKeys) sessionStorage.removeItem(key);
}

function rememberLogin(data) {
  clearStudent();
  sessionStorage.setItem('mm_token', data.token);
}

function signInAgain() {
  clearStudent();
  if (location.pathname !== '/app/login.html') location.replace('/app/login.html');
}

async function studentFetch(path, options = {}) {
  const token = sessionStorage.getItem('mm_token');
  if (!token) {
    signInAgain();
    throw new Error('Sign in required.');
  }
  const headers = new Headers(options.headers);
  headers.set('Authorization', 'Bearer ' + token);
  const res = await fetch(path, {...options, headers, mode: 'same-origin', redirect: 'error'});
  if (res.status === 401 || res.status === 403) signInAgain();
  if (!res.ok) throw new Error('Request unavailable.');
  return res;
}

async function endSession() {
  try {
    await studentFetch('/auth/logout', {method: 'POST', signal: AbortSignal.timeout(5000)});
  } catch {
    // Always remove the local token, including when the server is offline.
  } finally {
    signInAgain();
  }
}
