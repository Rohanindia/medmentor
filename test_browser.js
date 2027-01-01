// Run the actual inline scripts against a small DOM and same-origin HTTP mocks.
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const read = file => fs.readFileSync(path.join(__dirname, 'frontend', file), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
const token = randomUUID();

function storage() {
  const values = new Map();
  return {
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key),
    getItem: key => values.get(key) ?? null,
  };
}

function page(name, sessionStorage = storage()) {
  const requests = [];
  const nodes = new Map();
  function element(id) {
    if (!nodes.has(id)) nodes.set(id, {
      style:{}, value:'', classList:{add(){},remove(){},toggle(){}},
      getAttribute(){},setAttribute(){},addEventListener(){},remove(){},
      appendChild(){},querySelector(){return null;},blur(){},focus(){},
    });
    return nodes.get(id);
  }
  const localStorage = storage();
  localStorage.setItem('mm_token',randomUUID());
  const location = {pathname:'/app/'+name,replace(url){this.pathname=url;}};
  const ctx = vm.createContext({
    document:{getElementById:element,createElement:element,querySelectorAll:()=>[],
              documentElement:element('root'),body:element('body'),addEventListener(){}},
    localStorage,sessionStorage,location,Headers,AbortSignal,
    setTimeout:fn=>fn(),setInterval(){},clearInterval(){},addEventListener(){},
    alert(){}, navigator:{}, crypto:{randomUUID},
    fetch:async (url,opts={})=>{
      assert.ok(url.startsWith('/') && !url.startsWith('//'));
      const headers = new Headers(opts.headers);
      requests.push({url,authenticated:headers.get('Authorization')==='Bearer '+token});
      let data = {success:true,token,student:{},valid:true};
      if (url==='/colleges/list') data = {colleges:[]};
      if (url==='/tool') data = {available:false,result:'Lookup unavailable.'};
      if (url==='/chat' || url==='/voice/chat') data = {response:'Mock response'};
      if (url==='/voice/tts') data = {success:false};
      const status = url==='/expired' ? 401 : 200;
      return {status,ok:status===200,json:async()=>data};
    },
  });
  ctx.window = ctx;
  const html = read(name);
  assert.ok(html.includes('src="/app/session.js"'));
  vm.runInContext(read('session.js'),ctx);
  for (const [,src] of html.matchAll(/<script>([\s\S]*?)<\/script>/gi)) vm.runInContext(src,ctx);
  assert.ok(!localStorage.getItem('mm_token'));
  return {ctx,requests,element,sessionStorage};
}

async function run() {
  const login = page('login.html');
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
  assert.ok(login.sessionStorage.getItem('mm_token')===token);
  // A stale tab flag cannot replace acceptance verified for this account.
  login.sessionStorage.setItem('mm_terms_accepted','true');
  const {ctx,requests,element,sessionStorage} = page('index.html',login.sessionStorage);
  await tick();
  assert.equal(element('termsModal').style.display,'flex');
  await ctx.acceptTerms();
  assert.equal(element('termsModal').style.display,'none');
  assert.equal(await ctx.askGroq('test'),'Mock response');
  vm.runInContext("currentLanguage='hindi'",ctx);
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
  await ctx.handleLogout();
  assert.ok(requests.some(r=>r.url==='/auth/logout' && r.authenticated));
  assert.ok(!sessionStorage.getItem('mm_token'));
  sessionStorage.setItem('mm_token',token);
  await assert.rejects(ctx.studentFetch('/expired'));
  assert.ok(!sessionStorage.getItem('mm_token'));
  assert.equal(ctx.location.pathname,'/app/login.html');

  const admin=page('admin.html');
  admin.ctx.enterDashboard=async()=>{};
  admin.element('login-username').value=randomUUID();
  admin.element('login-password').value=randomUUID();
  await admin.ctx.handleLogin({preventDefault(){}});
  await admin.ctx.apiFetch('/admin/stats');
  assert.ok(admin.requests.some(r=>r.url==='/admin/stats' && r.authenticated));
  admin.ctx.logout();
  assert.ok(admin.requests.some(r=>r.url==='/admin/logout' && r.authenticated));
  assert.ok(!admin.sessionStorage.getItem('mm_admin_token'));
  console.log('Browser script regression passed.');
}

run().catch(err=>{
  console.error(err.name, err.stack.split('\n').filter(l=>l.trim().startsWith('at ')).slice(0,4));
  process.exitCode=1;
});
