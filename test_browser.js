// Run the actual inline scripts against a small DOM and same-origin HTTP mocks.
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const test = require('node:test');
const {randomUUID} = require('node:crypto');
const read = file => fs.readFileSync(path.join(__dirname, 'frontend', file), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));

function storage() {
  const values = new Map();
  return {
    writes: [],
    setItem(key, value) { this.writes.push(key); values.set(key, String(value)); },
    removeItem: key => values.delete(key),
    getItem: key => values.get(key) ?? null,
  };
}

function page(name, sessionStorage = storage(), cookies = new Set(), tabs) {
  const requests = [];
  const warnings = [];
  const listeners = new Map();
  const intervals = new Map();
  function listen(type, fn) {
    if (!listeners.has(type)) listeners.set(type, []);
    listeners.get(type).push(fn);
  }
  function emit(type, event = {}) {
    for (const fn of listeners.get(type) || []) fn(event);
  }
  const csrf = {auth: randomUUID(), admin: randomUUID()};
  const nodes = new Map();
  function element(id) {
    if (!nodes.has(id)) nodes.set(id, {
      style:{}, value:'', classList:{add(){},remove(){},toggle(){}},
      getAttribute(){},setAttribute(){},addEventListener(){},remove(){},
      appendChild(){},querySelector(){return null;},blur(){},focus(){},
      replaceChildren(){ nodes.clear(); },
    });
    return nodes.get(id);
  }
  const localStorage = storage();
  for (const store of [localStorage, sessionStorage]) {
    store.setItem('mm_token',randomUUID());
    store.setItem('mm_admin_token',randomUUID());
    store.writes.length = 0;
  }
  const location = {pathname:'/app/'+name,replace(url){this.pathname=url;}};
  const root = element('root');
  root.style.visibility = 'hidden';
  const ctx = vm.createContext({
    document:{getElementById:element,createElement:element,
              querySelectorAll:q=>q==='input, textarea' ? [...nodes.values()] : [],
              documentElement:root,body:element('body'),addEventListener:listen},
    localStorage,sessionStorage,location,Headers,AbortSignal,AbortController,
    setTimeout:fn=>fn(),clearTimeout(){},requestAnimationFrame:fn=>fn(),
    setInterval(fn, ms){intervals.set(fn, ms);return fn;},clearInterval:fn=>intervals.delete(fn),
    addEventListener:listen,
    alert(message){warnings.push(message);}, navigator:{}, crypto:{randomUUID},
    fetch:async (url,opts={})=>{
      assert.ok(url.startsWith('/') && !url.startsWith('//'));
      const headers = new Headers(opts.headers);
      const role = url.startsWith('/admin/') ? 'admin' : 'auth';
      const write = (opts.method || 'GET') !== 'GET';
      const safe = opts.credentials==='same-origin' && opts.mode==='same-origin'
        && opts.redirect==='error' && !headers.has('Authorization') && !headers.has('X-MedMentor-Client')
        && (!write || headers.get('X-CSRF-Token')===csrf[role]);
      requests.push({url, safe, authenticated:safe && cookies.has(role)});
      let data = {success:true,student:{name:'Synthetic learner',course:'MBBS'},valid:true};
      const reply = new Headers();
      if (url.endsWith('/csrf')) data = {csrf_token:csrf[role]};
      if (url.endsWith('/login') || url.endsWith('/register')) {
        cookies.add(role);
        csrf[role] = randomUUID();
        reply.set('X-CSRF-Token',csrf[role]);
      }
      const verifying = url==='/auth/verify' || url==='/admin/verify';
      if (verifying && cookies.has(role)) reply.set('X-CSRF-Token',csrf[role]);
      if (url==='/colleges/list') data = {colleges:[]};
      if (url==='/admin/students' || url==='/admin/sessions') {
        const rows = [{id:1,full_name:'Synthetic learner',email:'learner@synthetic.edu'}];
        data = {success:true,students:rows,sessions:rows};
      }
      if (url==='/tool') data = {available:false,result:'Lookup unavailable.'};
      if (url==='/chat' || url==='/voice/chat') data = {response:'Mock response'};
      if (url==='/voice/tts') data = {success:false};
      const status = url==='/expired' || (verifying && !cookies.has(role)) ? 401 : 200;
      if (url.endsWith('/logout')) cookies.delete(role);
      return {status,ok:status===200,headers:reply,json:async()=>status===200 ? data : {valid:false}};
    },
  });
  ctx.window = ctx;
  if (tabs) tabs.connect(ctx, emit);
  const html = read(name);
  assert.ok(html.includes('src="/app/session.js"'));
  assert.match(html, /<html [^>]*visibility:hidden/);
  vm.runInContext(read('session.js'),ctx);
  for (const [,src] of html.matchAll(/<script>([\s\S]*?)<\/script>/gi)) vm.runInContext(src,ctx);
  for (const store of [localStorage,sessionStorage]) {
    assert.equal(store.getItem('mm_token'),null);
    assert.equal(store.getItem('mm_admin_token'),null);
  }
  return {ctx,requests,element,sessionStorage,cookies,warnings,emit,intervals,root,nodes,
          evaluate:code=>vm.runInContext(code,ctx)};
}

async function run() {
  const registration = page('login.html');
  await tick();
  registration.element('regEmail').value='test@synthetic.edu';
  await registration.ctx.checkEmail(registration.element('regEmail'));
  assert.equal(registration.element('regEmail').className,'input success');
  registration.element('regName').value='Synthetic Student';
  registration.element('regCollege').value='Synthetic';
  registration.element('regCourse').value='MBBS';
  registration.element('regPassword').value=randomUUID();
  await registration.ctx.handleRegister({preventDefault(){}});
  assert.ok(registration.requests.some(r=>r.url==='/auth/register' && r.safe));
  assert.deepEqual(registration.sessionStorage.writes,[]);
  assert.deepEqual(registration.ctx.localStorage.writes,[]);
  registration.ctx.markTcScrolled();
  registration.element('tcAgreeCheck').checked=true;
  await registration.ctx.acceptTerms();
  assert.ok(registration.requests.some(r=>r.url==='/terms/accept' && r.authenticated));
  assert.deepEqual(registration.sessionStorage.writes,['mm_terms_accepted']);

  const login = page('login.html');
  await tick();
  const fetch = login.ctx.fetch;
  login.ctx.fetch = async () => { throw new Error('Offline'); };
  const address = login.element('regEmail');
  address.value='@synthetic.edu';
  await login.ctx.checkEmail(address);
  assert.equal(address.className,'input');
  assert.match(login.element('emailHint').textContent,/retry/i);
  login.ctx.fetch = fetch;
  login.element('loginEmail').value='test@synthetic.edu';
  login.element('loginPassword').value=randomUUID();
  await login.ctx.handleLogin({preventDefault(){}});
  assert.ok(login.cookies.has('auth'));
  assert.ok(login.requests.some(r=>r.url==='/auth/login' && r.safe));
  assert.ok(login.requests.some(r=>r.url==='/auth/csrf'));
  assert.deepEqual(login.sessionStorage.writes,[]);
  assert.deepEqual(login.ctx.localStorage.writes,[]);
  // A stale tab flag cannot replace acceptance verified for this account.
  login.sessionStorage.setItem('mm_terms_accepted','true');
  const {ctx,requests,element,sessionStorage,warnings} = page('index.html',login.sessionStorage,login.cookies);
  await tick();
  assert.equal(element('termsModal').style.display,'flex');
  await ctx.acceptTerms();
  assert.equal(element('termsModal').style.display,'none');
  assert.equal(await ctx.askGroq('test'),'Mock response');
  vm.runInContext("currentLanguage='hindi'",ctx);
  assert.equal(await ctx.askGroq('test'),'Mock response');
  vm.runInContext("currentLanguage='kannada'",ctx);
  assert.equal(await ctx.askGroq('test'),'Mock response');
  await ctx._checkSarvam();
  await ctx._speakWithSarvam('test','hindi',null);
  element('patientId').value='absent';
  const count = requests.length;
  assert.match(await ctx.runTutor('Check drug interactions'),/unavailable/);
  assert.equal(requests.length,count);
  assert.match(await ctx.runTutor('load patient case'),/unavailable/);
  assert.match(await ctx.runTutor('lab results'),/unavailable/);
  assert.equal(requests.length,count+2);
  for (const url of ['/auth/verify','/terms/accept','/chat','/voice/chat','/tool','/voice/tts/status','/voice/tts']) {
    assert.ok(requests.some(r=>r.url===url && r.authenticated),url);
  }
  assert.deepEqual(sessionStorage.writes,['mm_terms_accepted']);
  assert.deepEqual(ctx.localStorage.writes,[]);
  const online = ctx.fetch;
  ctx.fetch = async () => { throw new Error('Offline'); };
  assert.equal(await ctx.handleLogout(),false);
  assert.equal(warnings.length,1);
  assert.equal(ctx.location.pathname,'/app/index.html');
  ctx.fetch = online;
  await ctx.handleLogout();
  assert.ok(requests.some(r=>r.url==='/auth/logout' && r.authenticated));
  assert.ok(!login.cookies.has('auth'));
  assert.ok(!sessionStorage.getItem('mm_token'));
  assert.equal(ctx.location.pathname,'/app/login.html');
  const expired = page('index.html',storage(),new Set(['auth']));
  await tick();
  await assert.rejects(expired.ctx.studentFetch('/expired'));
  assert.ok(!expired.sessionStorage.getItem('mm_token'));
  assert.equal(expired.ctx.location.pathname,'/app/login.html');

  const admin=page('admin.html');
  await tick();
  admin.ctx.enterDashboard=async()=>{};
  admin.element('login-username').value=randomUUID();
  admin.element('login-password').value=randomUUID();
  await admin.ctx.handleLogin({preventDefault(){}});
  assert.ok(admin.requests.some(r=>r.url==='/admin/login' && r.safe));
  assert.deepEqual(admin.sessionStorage.writes,[]);
  assert.deepEqual(admin.ctx.localStorage.writes,[]);
  const refreshed=page('admin.html',admin.sessionStorage,admin.cookies);
  let restored=false;
  refreshed.ctx.enterDashboard=async()=>{ restored=true; };
  await tick();
  assert.ok(restored);
  await refreshed.ctx.apiFetch('/admin/students/1/toggle',{method:'PUT'});
  await refreshed.ctx.apiFetch('/admin/students/1',{method:'DELETE'});
  await admin.ctx.apiFetch('/admin/stats');
  assert.ok(admin.requests.some(r=>r.url==='/admin/stats' && r.authenticated));
  await admin.ctx.logout();
  assert.ok(admin.requests.some(r=>r.url==='/admin/logout' && r.authenticated));
  assert.ok(!admin.sessionStorage.getItem('mm_admin_token'));
  assert.ok(!admin.cookies.has('admin'));
  for (const req of [...registration.requests,...login.requests,...requests,...admin.requests,...refreshed.requests]) {
    assert.ok(req.safe,req.url);
  }
  console.log('Browser script regression passed.');
}

test('existing student and administrator browser flows', run);

// The browser excludes the sending tab from both event transports. Deliver
// events asynchronously so these tests also exercise the sender's own cleanup.
function browserTabs(fallback = false) {
  const cookies = new Set(['auth','admin']);
  const channels = new Set();
  const windows = new Set();
  const messages = [];
  function connect(ctx, emit) {
    windows.add(emit);
    const write = ctx.localStorage.setItem.bind(ctx.localStorage);
    ctx.localStorage.setItem = (key, newValue) => {
      write(key, newValue);
      messages.push([key, newValue]);
      for (const other of windows) {
        if (other !== emit) queueMicrotask(() => other('storage', {key, newValue}));
      }
    };
    if (!fallback) ctx.BroadcastChannel = class {
      constructor(name) { this.name = name; channels.add(this); }
      close() { channels.delete(this); }
      postMessage(data) {
        messages.push([this.name, data]);
        for (const other of channels) {
          if (other !== this && other.name === this.name) {
            queueMicrotask(() => other.onmessage({data}));
          }
        }
      }
    };
  }
  return {messages,cookies,open:name=>page(name,storage(),cookies,{connect})};
}

function assertCleared(tab, admin = false) {
  assert.equal(tab.evaluate('sessionEnded()'),true);
  assert.equal(tab.root.style.visibility,'hidden');
  assert.equal(tab.nodes.size,0);
  assert.equal(tab.intervals.size,0);
  assert.equal(tab.ctx.location.pathname,admin ? '/app/admin.html' : '/app/login.html');
  assert.equal(tab.evaluate('sessionProof === null && anonymousProof === null'),true);
  if (admin) {
    assert.equal(tab.evaluate('!allStudents.length && !allSessions.length && pendingDeleteId === null'),true);
  } else {
    assert.equal(tab.evaluate('!state.history.length && !state.patientId && !state.patientSummary && !state.loading'),true);
    assert.equal(tab.sessionStorage.getItem('mm_terms_accepted'),null);
  }
}

test('student logout clears chat, patient information and drafts in both tabs', async () => {
  const tabs = browserTabs();
  const first = tabs.open('index.html'), second = tabs.open('index.html');
  await tick();
  second.element('msgInput').value = 'Check drug interactions';
  await second.ctx.sendMessage();
  await second.ctx.acceptTerms();
  second.evaluate("state.patientId='example'; state.patientSummary='Synthetic summary'");
  const draft = second.element('msgInput');
  draft.value = 'Private draft';
  assert.equal(second.evaluate('state.history.length'),2);
  assert.equal(second.element('sidebarUserName').textContent,'Synthetic learner');
  await first.ctx.handleLogout();
  await tick();
  assert.equal(draft.value,'');
  assertCleared(first);
  assertCleared(second);
  assert.deepEqual(tabs.messages,[['mm_student_logout','logout']]);
  assert.ok(!second.requests.some(r=>r.url==='/auth/logout'));
});

test('administrator logout clears directory, session records and pending confirmation in both tabs', async () => {
  const tabs = browserTabs();
  const first = tabs.open('admin.html'), second = tabs.open('admin.html');
  await tick();
  assert.match(second.element('students-tbody').innerHTML,/learner@synthetic.edu/);
  assert.equal(second.evaluate('allSessions.length'),1);
  second.ctx.promptDelete(1,'Synthetic learner');
  const search = second.element('search-input');
  search.value = 'learner@synthetic.edu';
  await first.ctx.logout();
  await tick();
  assert.equal(search.value,'');
  assertCleared(first,true);
  assertCleared(second,true);
  assert.deepEqual(tabs.messages,[['mm_admin_logout','logout']]);
});

for (const fallback of [false,true]) {
  test('logout stays role-specific via ' + (fallback ? 'storage events' : 'BroadcastChannel'), async () => {
    for (const adminFirst of [true,false]) {
      const tabs = browserTabs(fallback);
      const student = tabs.open('index.html'), admin = tabs.open('admin.html');
      const peer = tabs.open(adminFirst ? 'admin.html' : 'index.html');
      await tick();
      if (adminFirst) await admin.ctx.logout();
      else await student.ctx.handleLogout();
      await tick();
      assertCleared(peer,adminFirst);
      const survivor = adminFirst ? student : admin;
      assert.ok(!survivor.evaluate('sessionEnded()'));
      assert.equal(survivor.root.style.visibility,'');
      assert.ok(tabs.cookies.has(adminFirst ? 'auth' : 'admin'));
      assert.equal(survivor.evaluate(adminFirst ? 'state.patientId' : 'allStudents.length'),adminFirst ? '' : 1);
      const key = adminFirst ? 'mm_admin_logout' : 'mm_student_logout';
      assert.deepEqual(tabs.messages,[[key,'logout']]);
      assert.equal((adminFirst ? admin : student).ctx.localStorage.getItem(key),null);
    }
  });
}

// Ignore abort deliberately and deliver late data to test the second line of
// defence, including responses that were already reading their JSON body.
function delayReply(tab, path, duringBody = false) {
  const original = tab.ctx.fetch;
  const pending = Promise.withResolvers();
  const reached = Promise.withResolvers();
  tab.ctx.fetch = async (url,opts) => {
    const reply = await original(url,opts);
    if (url !== path) return reply;
    if (duringBody) {
      const read = reply.json;
      reply.json = async () => { reached.resolve(opts.signal); await pending.promise; return read(); };
    } else {
      reached.resolve(opts.signal);
      await pending.promise;
    }
    return reply;
  };
  return {reached:reached.promise, release:pending.resolve};
}

test('delayed tutor response cannot restore chat after logout', async () => {
  const tabs = browserTabs();
  const a = tabs.open('index.html'), b = tabs.open('index.html');
  await tick();
  const delay = delayReply(b,'/chat');
  b.element('msgInput').value = 'Synthetic query';
  const send = b.ctx.sendMessage();
  const signal = await delay.reached;
  await a.ctx.handleLogout();
  assert.equal(signal.aborted,true);
  delay.release();
  await send;
  assertCleared(b);
});

test('administrator logout wins over in-flight JSON and prevents a late refresh timer', async () => {
  const tabs = browserTabs();
  const a = tabs.open('admin.html'), b = tabs.open('admin.html');
  const delay = delayReply(b,'/admin/students',true);
  const signal = await delay.reached;
  await a.ctx.logout();
  assert.equal(signal.aborted,true);
  delay.release();
  await tick();
  assertCleared(b,true);
});

test('history restoration checks the server before showing a cached page that missed logout', async () => {
  for (const admin of [false,true]) {
    const tabs = browserTabs();
    const name = admin ? 'admin.html' : 'index.html';
    const active = tabs.open(name), cached = tabs.open(name);
    await tick();
    cached.emit('pagehide',{persisted:true});
    assert.equal(cached.root.style.visibility,'hidden');
    await active.ctx.logoutSession();
    assert.ok(!cached.evaluate('sessionEnded()'));
    const delay = delayReply(cached,admin ? '/admin/verify' : '/auth/verify');
    cached.emit('pageshow',{persisted:true});
    await delay.reached;
    assert.equal(cached.root.style.visibility,'hidden');
    delay.release();
    await tick();
    assertCleared(cached,admin);
  }
});

test('session expiry in a foreground tab clears all tabs of that role', async () => {
  for (const admin of [false,true]) {
    const tabs = browserTabs();
    const name = admin ? 'admin.html' : 'index.html';
    const a = tabs.open(name), b = tabs.open(name);
    await tick();
    tabs.cookies.delete(admin ? 'admin' : 'auth');
    for (const [fn,ms] of a.intervals) if (ms===60000) fn();
    await tick();
    assertCleared(a,admin);
    assertCleared(b,admin);
  }
});

test('background content stays hidden until the returning session is verified', async () => {
  const tab = browserTabs().open('index.html');
  await tick();
  tab.ctx.document.hidden = true;
  tab.emit('visibilitychange');
  assert.equal(tab.root.style.visibility,'hidden');
  const delay = delayReply(tab,'/auth/verify');
  tab.ctx.document.hidden = false;
  tab.emit('visibilitychange');
  tab.emit('focus');
  await delay.reached;
  assert.equal(tab.root.style.visibility,'hidden');
  delay.release();
  await tick();
  assert.equal(tab.root.style.visibility,'');
  assert.equal(tab.element('sidebarUserName').textContent,'Synthetic learner');
  assert.equal(tab.requests.filter(r=>r.url==='/auth/verify').length,2);
});

test('a late positive focus check cannot reveal the page after a logout event', async () => {
  const tabs = browserTabs();
  const a = tabs.open('index.html'), b = tabs.open('index.html');
  await tick();
  const delay = delayReply(b,'/auth/verify',true);
  b.emit('focus');
  await delay.reached;
  await a.ctx.handleLogout();
  delay.release();
  await tick();
  assertCleared(b);
});

test('a different session on return cannot inherit the previous account’s chat', async () => {
  const tabs = browserTabs();
  const tab = tabs.open('index.html');
  await tick();
  tab.evaluate("state.history.push({content:'private'})");
  const fetch = tab.ctx.fetch;
  tab.ctx.fetch = async (...args) => {
    const reply = await fetch(...args);
    reply.headers.set('X-CSRF-Token',randomUUID());
    return reply;
  };
  tab.emit('focus');
  await tick();
  assertCleared(tab);
  assert.deepEqual(tabs.messages,[]);
});
