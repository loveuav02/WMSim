/* auth.js —— 登录 / 注册页共用的小工具与交互 */

/* 统一的 POST：返回 {ok, ...}，网络异常也包成 ok:false，避免页面白屏 */
async function api(path, body) {
  try {
    const r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    });
    return await r.json();
  } catch (e) {
    return { ok: false, msg: '无法连接本机服务，请确认 gui/app.py 还在运行' };
  }
}

/* ---------------- 用户类型下拉 ----------------
   选项来自后端 /api/roles（定义在 gui/auth.py 的 ROLE_META）。
   以后要加一类用户，只改后端那一处，这里不用动。 */
let CUR_ROLE = 'police';
let ROLE_LIST = [];
let setRole = null;

async function loadRoles() {
  try {
    const r = await fetch('/api/roles');
    const j = await r.json();
    ROLE_LIST = j.roles || [];
  } catch (e) {
    ROLE_LIST = [
      { key: 'police', cn: '公安用户', desc: '预警处置 · 设备布防' },
      { key: 'internal', cn: '内部用户', desc: '仿真推演 · 算法验证' }
    ];
  }
  return ROLE_LIST;
}

async function initRoleSelect(onChange) {
  const sel = document.getElementById('role');
  const hint = document.getElementById('rolehint');
  if (!sel) return;

  await loadRoles();
  sel.innerHTML = ROLE_LIST.map(r =>
    '<option value="' + r.key + '">' + r.cn + '</option>').join('');

  const q = new URLSearchParams(location.search);
  const want = q.get('role');
  if (want && ROLE_LIST.some(r => r.key === want)) sel.value = want;

  const sync = () => {
    CUR_ROLE = sel.value;
    const meta = ROLE_LIST.find(r => r.key === CUR_ROLE);
    if (hint) hint.textContent = meta && meta.desc ? meta.desc : '';
    if (onChange) onChange(CUR_ROLE);
  };
  setRole = (k) => { sel.value = k; sync(); };
  sel.onchange = sync;
  sync();
}


function setMsg(text, ok) {
  const el = document.getElementById('msg');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'msg' + (ok ? ' ok' : '');
}

/* 按钮防重复点击 */
function busy(btn, on, textOn) {
  btn.disabled = on;
  if (on) {
    btn.dataset.t = btn.textContent;
    btn.textContent = textOn || '处理中…';
  } else if (btn.dataset.t) {
    btn.textContent = btn.dataset.t;
  }
}
