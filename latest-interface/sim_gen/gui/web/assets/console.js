/* ============================ 状态 ============================ */
const state = { sensors:[], targets:[], fusion:"" };
let sid = 0, tid = 0, running = false;
let ME = null;                                  // 当前登录用户，由 /api/me 注入
const isPolice = () => !!ME && (ME.role_ui || ME.role) === "police";
let LIB = {}, ALGO = {}, FUSION = [], LIBVER = "";
let curKind = "active_radar";      // 布设页签当前显示的传感器类型
let curAlgoKind = "active_radar";  // 算法页签当前显示的传感器类型
let wpAddTarget = null;            // 非空 = 正在给第 i 个目标点地图加航点
let editorTab = null;
document.body.classList.toggle('embedded', new URLSearchParams(location.search).get('embed') === '1');

/* 传感器图标（emoji 徽章，老师 10-29 要求：把点换成图标） */
const KIND_EMOJI = {active_radar:"📡", passive_radar:"📶", optical:"📷", acoustic:"🎤"};
const KIND_EMOJI_CN = {active_radar:"雷达", passive_radar:"测向", optical:"光电", acoustic:"声学"};
function kindIcon(kind){
  const c = KIND_COLOR[kind] || "#334155";
  return L.divIcon({className:"", iconSize:[28,28], iconAnchor:[14,14],
    html:'<div style="width:26px;height:26px;border-radius:50%;background:#fff;border:2.5px solid '+c+
         ';box-shadow:0 1px 4px rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;'+
         'font-size:14px;line-height:1">'+(KIND_EMOJI[kind]||"📍")+'</div>'});
}
/* 目标图标（按类型） */
function tgtEmoji(t){
  if(t._type==="直升机") return "🚁";
  if(t._type==="固定翼") return "✈️";
  if(t._type==="巡飞弹" || t._type==="导弹") return "🚀";
  return "🛸";
}
function tgtIcon(t){
  return L.divIcon({className:"", iconSize:[30,30], iconAnchor:[15,15],
    html:'<div style="width:28px;height:28px;border-radius:50%;background:#fff;border:2.5px solid #b91c1c;'+
         'box-shadow:0 1px 4px rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;'+
         'font-size:15px;line-height:1">'+tgtEmoji(t)+'</div>'});
}

/* ============================ 页签 ============================ */
function showTab(n){
  if(!Number.isInteger(n) || n<0 || n>=TAB_COUNT) n = 0;
  const btn = document.getElementById('tab'+n);
  if(btn && getComputedStyle(btn).display === 'none') n = 0;   // 当前角色看不到的页签，退回第一页
  editorTab = n;
  const panel = document.getElementById('editor_panel');
  panel.hidden = false;
  panel.classList.toggle('library-panel', n===5 || n===6);
  document.getElementById('editor_title').textContent = TAB_LABELS[n];
  for(let i=0;i<TAB_COUNT;i++){
    document.getElementById('tab'+i).classList.toggle('active', i===n);
    document.getElementById('tab'+i).setAttribute('aria-expanded', String(i===n));
    document.getElementById('pane'+i).classList.toggle('active', i===n);
  }
  document.querySelector('.editor-content').scrollTop = 0;
  if(n === 5) renderLibrary();
  if(n === 6) ensureEvalFrame();
}
function ensureEvalFrame(force){
  /* 算法评估报表懒加载；force=true 时带时间戳强制刷新 */
  const frame = document.getElementById('eval_frame');
  if(!frame) return;
  if(force || !frame.hasAttribute('src')) frame.src = frame.dataset.src + (force ? '?t=' + Date.now() : '');
}
function toggleEditor(n){
  if(editorTab===n) closeEditorPanel();
  else showTab(n);
}
function closeEditorPanel(restoreFocus = false){
  const previous = editorTab;
  editorTab = null;
  document.getElementById('editor_panel').hidden = true;
  for(let i=0;i<TAB_COUNT;i++){
    document.getElementById('tab'+i).classList.remove('active');
    document.getElementById('tab'+i).setAttribute('aria-expanded','false');
  }
  if(restoreFocus && previous!==null) document.getElementById('tab'+previous).focus();
}
function initWorkspace(){
  const toolbar = document.getElementById('map_toolbar');
  const stage = document.querySelector('.perception-stage');
  const update = ()=>stage.style.setProperty('--toolbar-bottom', (toolbar.offsetTop+toolbar.offsetHeight)+'px');
  new ResizeObserver(update).observe(toolbar);
  update();
  document.addEventListener('keydown', event=>{
    if(event.key!=='Escape' || document.querySelector('dialog[open]')) return;
    const modalOpen = [...document.querySelectorAll('body>div[id$="modal"]')]
      .some(modal=>getComputedStyle(modal).display!=='none');
    if(!modalOpen && !placeMode && wpAddTarget===null) closeEditorPanel(true);
  });
  document.addEventListener('fullscreenchange', ()=>{
    const fullscreen = !!document.fullscreenElement;
    const button = document.getElementById('btn_map_fullscreen');
    button.textContent = fullscreen ? '退出全屏' : '全屏';
    button.setAttribute('aria-pressed',String(fullscreen));
  });
}
async function toggleMapFullscreen(){
  try{
    if(document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  }catch(error){ log('暂时无法进入全屏，可使用浏览器全屏查看地图。'); }
}

/* ======================== 角色化界面（公安版 / 内部版） ========================
   11-03 组会：公安用户不关注模型细节，但要能配；11-04 老师补充：功能一个都不能少，
   要做的是「操作和交互逻辑」不一样。所以两套界面用同一份 HTML、同一套接口，
   只换：页签字、术语、默认顺序、控件形态、确认文案、留痕方式。
   以后再加角色：在 auth.ROLE_META 里加一项 + 在这里加一个 UI_MODES 条目即可。 */
const UI_MODES = {
  police: {
    title: '低空融合探测系统 · 预案编成',
    tabs: ['预案信息', '设备布设', '目标与威胁', '算法配置', '预案下发', '库管理', '算法评估'],
    geo: '辖区信息', sim: '预案参数', hub: '指挥中心'
  },
  internal: {
    title: '低空融合探测系统 · 想定编辑',
    tabs: ['想定信息', '传感器布设', '目标与航迹', '算法配置', '想定运行', '库管理', '算法评估'],
    geo: '地理信息', sim: '仿真参数', hub: '主控中心'
  }
};

const TAB_NO = ['①', '②', '③', '④', '⑤', '⑥', '⑦'];
const TAB_COUNT = 7;
let TAB_LABELS = UI_MODES.internal.tabs;
let UI_MODE = 'internal';

function relabelTabs(){
  /* 编号跟随 DOM 顺序（库管理在最左、算法评估在最右，11-18 调整） */
  let k = 0;
  document.querySelectorAll('nav.tabs button[id^="tab"]').forEach(b => {
    /* 用计算样式判断，CSS 里隐藏的页签（比如公安版的目标页）也能被跳过 */
    if(getComputedStyle(b).display === 'none') return;
    b.textContent = TAB_NO[k++] + ' ' + TAB_LABELS[parseInt(b.id.slice(3), 10)];
  });
}

function applyRole(me){
  UI_MODE = me.role_ui || (me.role === 'police' ? 'police' : 'internal');
  const ui = UI_MODES[UI_MODE] || UI_MODES.internal;
  const police = UI_MODE === 'police';

  document.body.dataset.role = UI_MODE;
  document.getElementById('app_title').textContent = ui.title;
  TAB_LABELS = ui.tabs;
  relabelTabs();

  /* 术语：只换叫法，字段和接口一律不动 */
  const setTxt = (id, t) => { const e = document.getElementById(id); if(e) e.textContent = t; };
  setTxt('h_geo', ui.geo);
  if(police){
    const TERMS = {
      sim: '预案参数', hub: '指挥中心', dev: '设备布设', tgt: '目标与威胁',
      save: '预案保存与调用', run: '预案下发',
      btn_load: '📂 调用预案', btn_save: '💾 保存预案', btn_run: '▶ 下发启动'
    };
    document.querySelectorAll('[data-rl]').forEach(el => {
      const t = TERMS[el.dataset.rl];
      if(t) el.innerHTML = t;
    });
  }

  /* 算法页：两版都是同一份配置，公安版只换叫法（功能不减少） */
  setTxt('algo_title_txt', '算法配置');

  /* 数据来源只对内部用户有意义（实测回放 / 实时接入） */
  const dr = document.getElementById('datarow');
  if(dr) dr.style.display = police ? 'none' : '';

  document.getElementById('who').innerHTML =
    '<span class="badge' + (police ? ' police' : '') + '">' + me.role_cn + '</span>' +
    '<a href="/portal#perception" style="color:#dbeafe;text-decoration:none">返回三个世界</a>' +
    '<button onclick="doLogout()">退出登录</button>';
}

/* ---------------- 公安版：预案模板 ---------------- */
const PLANS = {
  daily: {area: 8,  dur: 60,  tip: '日常巡防：覆盖 8 km、1 小时，适合常态值守'},
  key:   {area: 5,  dur: 120, tip: '重点布防：覆盖 5 km、2 小时，适合重大活动期间'},
  emerg: {area: 3,  dur: 180, tip: '应急处突：覆盖 3 km、3 小时，全部设备投入'}
};

function applyPlan(k){
  const p = PLANS[k];
  if(!p) return;
  document.getElementById('s_area').value = p.area;
  document.getElementById('s_dur').value = p.dur;
  document.querySelectorAll('#plan_card .plan').forEach(b => b.classList.remove('on'));
  const btn = document.querySelector('#plan_card .plan[onclick*="'+k+'"]');
  if(btn) btn.classList.add('on');
  document.getElementById('plan_hint').textContent = p.tip;
  renderMap();
  const on = document.querySelector('#plan_card .plan.on b');
  log('【预案】已套用：' + (on ? on.textContent : k) +
      '　范围 ' + p.area + ' km，时长 ' + p.dur + ' s');
}

/* ---------------- 公安版：目标处置（留痕） ---------------- */
const DISP_STEPS = ['待处置', '已核查', '已处置'];

function disposeTarget(i){
  const t = state.targets[i];
  if(!t) return;
  const cur = DISP_STEPS.indexOf(t._disp || '待处置');
  const next = DISP_STEPS[Math.min(cur + 1, DISP_STEPS.length - 1)];
  if(!confirm('确认将目标「' + t.name + '」状态改为「' + next + '」？\n操作将记入处置记录。')) return;
  t._disp = next;
  const who = (ME && (ME.display_name || ME.username)) || '当前用户';
  const ts = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  log('【处置】' + t.name + ' → ' + next + '　操作人：' + who + '　' + ts);
  render();
}

async function doLogout(){
  try{ await fetch('/api/logout', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}); }catch(e){}
  location.href = '/login';
}

/* ============================ 目标预设（型号库） ============================ */
const PRESET = {
  "无人机":  {model:"DJI_M300", class_cn:"无人机", rcs_m2:0.05, rcs_sigma:0.01, speed_mps:25, max_accel:4,
             rf_ghz:2.44, pw_us:10, prf_hz:1500, pa_db:40, spl_db:72, peak_hz:130,
             size:[1.2,1.0,0.45], rgb:[0.28,0.30,0.32], threat:0.45, grade:"低威胁", func:"侦察"},
  "巡飞弹":  {model:"BGM109E", class_cn:"巡飞弹", rcs_m2:0.35, rcs_sigma:0.08, speed_mps:60, max_accel:8,
             rf_ghz:9.25, pw_us:12, prf_hz:2000, pa_db:47, spl_db:88, peak_hz:95,
             size:[3.2,0.7,0.8], rgb:[0.45,0.42,0.36], threat:0.89, grade:"高威胁", func:"进攻"},
  "直升机":  {model:"Z9", class_cn:"直升机", rcs_m2:3.50, rcs_sigma:0.80, speed_mps:55, max_accel:3,
             rf_ghz:9.00, pw_us:20, prf_hz:1200, pa_db:52, spl_db:102, peak_hz:60,
             size:[12.0,3.0,4.0], rgb:[0.32,0.36,0.30], threat:0.70, grade:"中威胁", func:"侦察"},
  "导弹":    {model:"AIM120", class_cn:"导弹", rcs_m2:0.10, rcs_sigma:0.05, speed_mps:300, max_accel:40,
             rf_ghz:15.0, pw_us:5, prf_hz:4000, pa_db:44, spl_db:95, peak_hz:220,
             size:[3.7,0.5,0.5], rgb:[0.55,0.55,0.58], threat:0.95, grade:"高威胁", func:"进攻"}
};
const KIND_CN = {active_radar:"主动雷达", passive_radar:"被动测向", optical:"光学", acoustic:"声学"};
const KIND_CLS= {active_radar:"t1", passive_radar:"t2", optical:"t3", acoustic:"t4"};

/* ============================ 传感器布设（按类型分小页签） ============================ */
function centerAlt(){ return +document.getElementById('s_alt').value || 0; }

function showKind(k, modelKey){
  curKind = k;
  ['active_radar','passive_radar','optical','acoustic'].forEach(x=>
    document.getElementById('kt_'+x).classList.toggle('active', x===k));
  document.getElementById('btn_esmnet').style.display = (k==='passive_radar') ? '' : 'none';
  initLibSelect();       // 型号下拉框只留当前类型的
  if(modelKey && LIB[modelKey]?.kind===k) document.getElementById('model_pick').value = modelKey;
  document.getElementById('map_place_kind').value = 'sensor:'+document.getElementById('model_pick').value;
  render();
}

function showAlgoKind(k){
  curAlgoKind = k;
  ['active_radar','passive_radar','optical','acoustic'].forEach(x=>
    document.getElementById('at3_'+x).classList.toggle('active', x===k));
  render();
}

function addSensor(modelKey, preset){
  const lib = LIB[modelKey]; if(!lib) return;
  const s = Object.assign({
    _id: ++sid, model: modelKey,
    name: lib.model + "-" + (state.sensors.filter(x=>x.model===modelKey).length+1),
    position: [ +document.getElementById('s_lon').value,
                +document.getElementById('s_lat').value,
                centerAlt() ],                     // 默认贴地
    _ground: true,                                 // 贴地开关
    boresight_az_deg: 0, boresight_el_deg: 0,
    algorithm: ALGO[lib.kind] ? ALGO[lib.kind][0] : ""
  }, preset||{});
  if(preset && preset.position) s._ground = !!preset._ground;   // 地图落点默认贴地
  state.sensors.push(s);
  render();
}
function addFromLib(){
  const key = document.getElementById('model_pick').value;
  if(!key){ log("请先在传感器库里选一个型号。"); return; }
  addSensor(key);
  log("已布设【"+LIB[key].model+"】：性能取自库（不可改），只需填位置" +
      (LIB[key].directional ? "和探测方向。" : "。"));
}
function addEsmNet(){
  const lon=+document.getElementById('s_lon').value, lat=+document.getElementById('s_lat').value;
  // 约 3km 布站（10km 防护区按正三角形布，太近会挤在中心、交叉定位基线也太短）
  const pts=[[lon, lat+0.027], [lon+0.035, lat-0.025], [lon-0.035, lat-0.025]];
  pts.forEach((p,i)=>addSensor('esm_station', {position:[p[0],p[1],centerAlt()], _ground:false,
                                               name:"被动测向站-"+["北","东南","西南"][i]}));
  log("已布设 3 站组网");
}
function delSensor(i){
  if(running) return;
  const s = state.sensors[i];
  if(isPolice() && !confirm('确认撤除点位「' + s.name + '」？\n撤除后该点位覆盖区域将失去探测能力。')) return;
  state.sensors.splice(i, 1); render();
}
function setS(i,k,v){
  const s=state.sensors[i];
  if(k==='position'){ s[k]=v.map(Number); }
  else if(k==='_ground'){
    s._ground = v;
    if(s._ground) s.position[2] = centerAlt();     // 贴地：高度自动取地面海拔
  }
  else { s[k] = (v===''? '' : (isNaN(+v)? v : +v)); }
  render();
}

/* ============================ 目标 ============================ */
function addTarget(type, preset){
  const p = PRESET[type] || PRESET["无人机"];
  const lon=+document.getElementById('s_lon').value, lat=+document.getElementById('s_lat').value;
  const t = Object.assign({
    _id: ++tid, _type: (p.class_cn || type), id: state.targets.length+1, name:type, model:p.model, class_cn:p.class_cn,
    team:0, rcs_m2:p.rcs_m2, rcs_sigma:p.rcs_sigma, speed_mps:p.speed_mps, max_accel:p.max_accel,
    start_offset_s:0,
    emitter:{rf_ghz:p.rf_ghz, pw_us:p.pw_us, prf_hz:p.prf_hz, pa_db:p.pa_db, inner_mod:"LFM", inter_mod:"N/A"},
    acoustic:{spl_db:p.spl_db, spectrum_peak_hz:p.peak_hz, directivity:0.7},
    optical:{size_m:p.size.slice(), rgb:p.rgb.slice()},
    threat:{value:p.threat, grade:p.grade, function:p.func},
    _wpText: [[lon-0.020, lat-0.012, 300],[lon-0.008, lat-0.014, 300],
              [lon+0.008, lat-0.012, 300],[lon+0.020, lat-0.004, 300]]
               .map(w=>[+w[0].toFixed(5), +w[1].toFixed(5), w[2]].join(', ')).join('\n'),
    _count: 1, _spacing_m: 60
  }, preset||{});
  state.targets.push(t); render();
}
function addSwarm(){
  addTarget("无人机", {_count:5, name:"无人机编队", team:1, _spacing_m:50, speed_mps:22});
  log("编队 5 架");
}
function delTarget(i){
  if(running) return;
  const t = state.targets[i];
  if(isPolice() && !confirm('确认从预案中移除目标「' + t.name + '」？\n移除后该目标不再参与预警研判。')) return;
  if(wpAddTarget===i){ wpAddTarget=null; wpAutoEndId=null; }
  else if(wpAddTarget!==null && wpAddTarget>i) wpAddTarget--;
  state.targets.splice(i, 1); render();
}
function setT(i,k,v){
  const t=state.targets[i];
  if(['rcs_m2','rcs_sigma','speed_mps','max_accel','start_offset_s','_count','_spacing_m','id','team'].includes(k)) t[k]=+v;
  else if(k.startsWith('emitter.')) t.emitter[k.split('.')[1]] = (k.endsWith('hz')||k.endsWith('us')||k.endsWith('db')||k.endsWith('ghz')) ? +v : v;
  else if(k.startsWith('acoustic.')) t.acoustic[k.split('.')[1]] = +v;
  else if(k.startsWith('threat.')) t.threat[k.split('.')[1]] = (k==='threat.value') ? +v : v;
  else if(k==='optical.size') t.optical.size_m = v.split(',').map(Number);
  else t[k]= (v===''? '' : (isNaN(+v)? v : +v));
  render();
}
function setWp(i,v){ state.targets[i]._wpText = v; render(); }
function setWpAdd(i){
  if(running) return;
  wpAddTarget = (wpAddTarget===i) ? null : i;
  wpAutoEndId = null;
  placeMode = false;
  if(wpAddTarget!==null){ closeEditorPanel(); log('加航点：'+state.targets[i].name); }
  render();
}
function linePoints(w, mode, az, km){
  const n  = mode==='ring' ? 8 : 4;
  const dlat=111.32, dlon=111.32*Math.cos(w[1]*Math.PI/180);
  const pts=[];
  if(mode==='ring'){
    for(let k=0;k<n;k++){ const a=(az+360*k/n)*Math.PI/180;
      pts.push([ (w[0]+km/dlon*Math.sin(a)).toFixed(5), (w[1]+km/dlat*Math.cos(a)).toFixed(5), w[2] ]); }
    pts.push(pts[0].slice());
  } else {
    for(let k=0;k<n;k++){ const f=k/(n-1)*km, a=az*Math.PI/180;
      pts.push([ (w[0]+f*Math.sin(a)/dlon).toFixed(5), (w[1]+f*Math.cos(a)/dlat).toFixed(5), w[2] ]); }
  }
  return pts.map(p=>p.join(', ')).join('\n');
}
function genLine(i, mode){
  const t=state.targets[i];
  const w = t._wpText.trim().split('\n')[0].split(',').map(Number);
  const az = +prompt("航向角(度，0=正北，90=正东)：", mode==='ring'? "0":"45"); if(az===null) return;
  const km = +prompt("航程(km)：", mode==='ring'? "2":"6"); if(!km) return;
  t._wpText = linePoints(w, mode, az, km); render();
}
function genLineEdit(mode){
  if(editTgt===null) return;
  const ta = document.getElementById('te_wp');
  const w = ta.value.trim().split('\n')[0].split(',').map(Number);
  const az = +prompt("航向角(度，0=正北，90=正东)：", mode==='ring'? "0":"45"); if(az===null) return;
  const km = +prompt("航程(km)：", mode==='ring'? "2":"6"); if(!km) return;
  ta.value = linePoints(w, mode, az, km);
  wpInfo();
}
function wpInfo(){
  const v = document.getElementById('te_wp').value.trim();
  document.getElementById('te_wpinfo').textContent = v ? (v.split('\n').filter(x=>x.trim()).length + ' 个点') : '无';
}
function wpFromModal(){
  if(editTgt===null) return;
  const i = editTgt;
  saveTargetEdit(true);
  closeTargetEdit();
  setWpAdd(i);
  log('在地图上点击添加航点');
}

/* ============================ 修改传感器 ============================ */
let editIdx = null;
function openSensorEdit(i){
  if(running) return;
  const s = state.sensors[i];
  updateUeCorrespondence(L.latLng(s.position[1],s.position[0]));
  const lib = LIB[s.model] || {};
  const kind = lib.kind || s.kind;
  editIdx = i;
  document.getElementById('se_name').value = s.name;
  document.getElementById('se_model').innerHTML =
    Object.keys(LIB).filter(k=>LIB[k].kind===kind)
      .map(k=>"<option value='"+k+"'"+(k===s.model?' selected':'')+">"+LIB[k].model+"</option>").join('');
  document.getElementById('se_lon').value = s.position[0];
  document.getElementById('se_lat').value = s.position[1];
  document.getElementById('se_alt').value = s.position[2];
  document.getElementById('se_ground').checked = !!s._ground;
  document.getElementById('se_az').value = s.boresight_az_deg || 0;
  document.getElementById('se_el').value = s.boresight_el_deg || 0;
  const a = s.access || {proto:"sim", addr:"", port:""};
  document.getElementById('se_proto').value = a.proto || "sim";
  document.getElementById('se_addr').value = a.addr || "";
  document.getElementById('se_port').value = a.port || "";
  onProtoChange();
  document.getElementById('se_dirrow').style.display = lib.directional ? '' : 'none';
  document.getElementById('sensor_modal').style.display = '';
}
function onProtoChange(){
  const proto = document.getElementById('se_proto').value;
  const net = (proto === 'udp' || proto === 'tcp' || proto === 'rtsp');
  document.getElementById('se_addrwrap').style.display = net ? '' : 'none';
  document.getElementById('se_portwrap').style.display = net ? '' : 'none';
}
function onEditModelChange(){
  const lib = LIB[document.getElementById('se_model').value] || {};
  document.getElementById('se_dirrow').style.display = lib.directional ? '' : 'none';
}
function saveSensorEdit(){
  if(running) return;
  if(editIdx===null) return;
  const s = state.sensors[editIdx];
  const m = document.getElementById('se_model').value;
  if(!m){ closeSensorEdit(); return; }
  const lib = LIB[m] || {};
  s.name = document.getElementById('se_name').value.trim() || s.name;
  s.model = m;
  s.kind = lib.kind || s.kind;
  s.position = [ +document.getElementById('se_lon').value,
                 +document.getElementById('se_lat').value,
                 +document.getElementById('se_alt').value ];
  s._ground = document.getElementById('se_ground').checked;
  if(s._ground) s.position[2] = centerAlt();
  s.boresight_az_deg = +document.getElementById('se_az').value || 0;
  s.boresight_el_deg = +document.getElementById('se_el').value || 0;
  const proto = document.getElementById('se_proto').value;
  s.access = (proto === 'sim') ? {proto:"sim"} : {
    proto: proto,
    addr: document.getElementById('se_addr').value.trim(),
    port: +document.getElementById('se_port').value || 0
  };
  updateUeCorrespondence(L.latLng(s.position[1],s.position[0]));
  closeSensorEdit();
  render();
}
function closeSensorEdit(){ document.getElementById('sensor_modal').style.display='none'; editIdx=null; }

/* ============================ 自定义目标 ============================ */
function openTargetModal(){ document.getElementById('tgt_modal').style.display=''; }
function closeTargetModal(){ document.getElementById('tgt_modal').style.display='none'; }
async function saveCustomTarget(){
  const name = document.getElementById('tg_name').value.trim();
  if(!name){ document.getElementById('tg_name').focus(); return; }
  const size = document.getElementById('tg_size').value.split(',').map(x=>parseFloat(x.trim()));
  const rcs = +document.getElementById('tg_rcs').value || 0.05;
  const grade = document.getElementById('tg_grade').value;
  const p = {
    model: document.getElementById('tg_model').value.trim() || name,
    class_cn: document.getElementById('tg_class').value,
    rcs_m2: rcs, rcs_sigma: +(rcs*0.2).toFixed(3),
    speed_mps: +document.getElementById('tg_speed').value || 25,
    max_accel: +document.getElementById('tg_acc').value || 4,
    rf_ghz: +document.getElementById('tg_rf').value || 2.44, pw_us:10, prf_hz:1500, pa_db:40,
    spl_db: +document.getElementById('tg_spl').value || 72,
    peak_hz: +document.getElementById('tg_peak').value || 130,
    size: (size.length===3 && size.every(x=>!isNaN(x))) ? size : [1.2,1.0,0.45],
    rgb: [0.35,0.37,0.40],
    threat: grade.indexOf('高')>=0 ? 0.88 : (grade.indexOf('中')>=0 ? 0.65 : 0.40),
    grade: grade, func: "侦察"
  };
  PRESET[name] = p;
  initMapPlaceSelect();
  closeTargetModal();
  addTarget(name);
  try { await post('/api/target_library_add', {name:name, preset:p}); } catch(e){}
  log('目标：'+name);
}

/* ============================ 修改目标 ============================ */
let editTgt = null;
function openTargetEdit(i){
  if(running) return;
  const t = state.targets[i];
  editTgt = i;
  document.getElementById('te_title').textContent = '修改目标 · ' + (t._type||'');
  document.getElementById('te_name').value = t.name;
  document.getElementById('te_count').value = t._count;
  document.getElementById('te_spacing').value = t._spacing_m;
  document.getElementById('te_speed').value = t.speed_mps;
  document.getElementById('te_accel').value = t.max_accel;
  document.getElementById('te_rcs').value = t.rcs_m2;
  document.getElementById('te_delay').value = t.start_offset_s;
  document.getElementById('te_grade').value = t.threat.grade;
  document.getElementById('te_wp').value = t._wpText;
  wpInfo();
  document.getElementById('tgt_edit_modal').style.display = '';
}
function saveTargetEdit(keepOpen){
  if(running) return;
  if(editTgt===null) return;
  const t = state.targets[editTgt];
  const g = document.getElementById('te_name').value.trim();
  if(g) t.name = g;
  t._count = Math.max(1, +document.getElementById('te_count').value || 1);
  t._spacing_m = +document.getElementById('te_spacing').value || 50;
  t.speed_mps = +document.getElementById('te_speed').value || 20;
  t.max_accel = +document.getElementById('te_accel').value || 4;
  t.rcs_m2 = +document.getElementById('te_rcs').value || 0.05;
  t.start_offset_s = +document.getElementById('te_delay').value || 0;
  t.threat.grade = document.getElementById('te_grade').value;
  t.threat.value = t.threat.grade.indexOf('高')>=0 ? 0.88 : (t.threat.grade.indexOf('中')>=0 ? 0.65 : 0.40);
  t._wpText = document.getElementById('te_wp').value;
  if(!keepOpen) closeTargetEdit();
  render();
}
function closeTargetEdit(){ document.getElementById('tgt_edit_modal').style.display='none'; editTgt=null; }

/* ============ 航迹平滑：向心 Catmull-Rom（与 simgen/trajectory.py 同一算法） ============ */
const M_PER_DEG = 111320;
function catmullRom3(wp, samples){
  const n = wp.length;
  if(n < 2) return wp.slice();
  const lat0 = wp[0][1];
  const mx = M_PER_DEG * Math.cos(lat0*Math.PI/180), my = M_PER_DEG;
  const P = wp.map(w=>[w[0]*mx, w[1]*my, w[2]]);
  const d3 = (a,b)=>Math.sqrt((b[0]-a[0])*(b[0]-a[0])+(b[1]-a[1])*(b[1]-a[1])+(b[2]-a[2])*(b[2]-a[2]));
  const closed = d3(P[0], P[n-1]) < 1.0;
  const ext = closed ? [P[n-1]].concat(P, [P[0], P[1]]) : [P[0]].concat(P, [P[n-1]]);
  const segs = closed ? n : n-1;
  const L = (a,b,t)=>[a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t, a[2]+(b[2]-a[2])*t];
  const out = [];
  for(let i=0;i<segs;i++){
    const p0=ext[i], p1=ext[i+1], p2=ext[i+2], p3=ext[i+3];
    const t0 = 0, t1 = t0 + Math.max(Math.pow(d3(p0,p1), .5), 1e-6),
          t2 = t1 + Math.max(Math.pow(d3(p1,p2), .5), 1e-6),
          t3 = t2 + Math.max(Math.pow(d3(p2,p3), .5), 1e-6);
    for(let k=0;k<samples;k++){
      const t = t1 + (t2-t1)*k/samples;
      const a1 = L(p0,p1,(t-t0)/(t1-t0)), a2 = L(p1,p2,(t-t1)/(t2-t1)), a3 = L(p2,p3,(t-t2)/(t3-t2));
      const b1 = L(a1,a2,(t-t0)/(t2-t0)), b2 = L(a2,a3,(t-t1)/(t3-t1));
      out.push(L(b1,b2,(t-t1)/(t2-t1)));
    }
  }
  out.push(closed ? P[0] : P[n-1]);
  return out.map(q=>[q[0]/mx, q[1]/my, q[2]]);
}

/* ============================ 布设地图（原道路地图，与 UE 场景地理对应） ============================ */
const KIND_COLOR = {active_radar:"#1d4ed8", passive_radar:"#d97706", optical:"#059669", acoustic:"#7c3aed"};
let map = null, mapLayers = null, placeMode = false, lastMapKey = "";
const PHYSICAL_SCENE_KEY = 'simgen.physicalScene';
const UE_SCENES = {
  tiananmen: {
    overview:'/web/physical/beijing-tiananmen-10km',
    image:'/web/physical/beijing-tiananmen-10km.jpg?v=20261113-loaded-square',
    name:'北京 · 天安门 10 km × 10 km', lon:116.397, lat:39.909
  },
  beihang: {
    overview:'/web/physical/beihang-campus-5km',
    image:'/web/physical/beihang-campus-5km.jpg?v=20261116-building2',
    name:'北京 · 北航海淀校区 5 km × 5 km', lon:116.3441426, lat:39.9817256
  }
};
let ueSceneMap = null, ueSceneId = 'tiananmen', lastMapPoint = null;
let wpAutoEndId = null;

function sceneIdFromCenter(lon,lat){
  let best='tiananmen', distance=Infinity;
  for(const [id,scene] of Object.entries(UE_SCENES)){
    const d=Math.hypot((+lon)-scene.lon,(+lat)-scene.lat);
    if(d<distance){best=id;distance=d;}
  }
  return distance<0.03 ? best : ueSceneId;
}
async function loadUeScene(id,persist=true){
  if(!UE_SCENES[id]) id='tiananmen';
  const scene=UE_SCENES[id];
  ueSceneId=id;
  try{
    const response=await fetch(scene.overview+'.json',{cache:'no-store'});
    if(!response.ok) throw new Error('UE 场景地理信息读取失败');
    ueSceneMap=createUeSceneCRS(await response.json());
  }catch(error){ ueSceneMap=null; }
  const compare=document.getElementById('ue_compare_image');
  compare.src=scene.image;
  compare.alt='与物理世界相同的'+scene.name+'场景，仅用于位置对照';
  document.getElementById('btn_ue_compare').disabled=!ueSceneMap;
  if(persist) localStorage.setItem(PHYSICAL_SCENE_KEY,id);
  if(map){ lastMapKey=''; renderMap(); updateUeCorrespondence(); }
}

function parseWpText(txt){
  return (txt||"").trim().split('\n').filter(x=>x.trim())
    .map(l=>l.split(',').map(x=>parseFloat(x.trim())))
    .filter(w=>w.length===3 && w.every(x=>!isNaN(x)));
}
async function initMap(){
  const box = document.getElementById('map');
  if(typeof L === 'undefined'){
    box.innerHTML = '<div class="muted" style="padding:24px">地图组件加载失败</div>';
    return;
  }
  // All editor data remains WGS84. Only the road-tile display uses GCJ-02.
  map = L.map('map', {zoomControl:false, attributionControl:false,zoomSnap:0.25,crs:createRoadMapCRS()});
  L.control.zoom({position:'bottomright'}).addTo(map);
  L.tileLayer('/tiles/{z}/{x}/{y}.png', {maxZoom:18, minZoom:3}).addTo(map);
  mapLayers = L.layerGroup().addTo(map);
  map.on('click', onMapClick);
  renderMap();
  await loadUeScene(sceneIdFromCenter(
    document.getElementById('s_lon').value,
    document.getElementById('s_lat').value), true);
  window.addEventListener('resize', ()=>{ if(map) map.invalidateSize(); });
  new ResizeObserver(()=>map.invalidateSize({pan:false})).observe(box);
  window.addEventListener('message', event=>{
    if(event.origin===location.origin && event.data?.type==='world-visible' && map){
      requestAnimationFrame(()=>map.invalidateSize());
    }
  });
  document.addEventListener('keydown', event=>{
    if(event.key==='Escape' && (placeMode || wpAddTarget!==null)) finishMapWaypoints();
  });
  document.getElementById('btn_ue_compare').disabled = !ueSceneMap;
  lastMapPoint = L.latLng(num(document.getElementById('s_lat').value,39.909),
                          num(document.getElementById('s_lon').value,116.397));
  lastMapKey = '';
  renderMap();
}
function isUeSceneCompatible(){
  if(!ueSceneMap || document.getElementById('s_coordbase').value!=='WGS84') return false;
  const lon = num(document.getElementById('s_lon').value,116.397);
  const lat = num(document.getElementById('s_lat').value,39.909);
  const half = num(document.getElementById('s_area').value,10)*500;
  const p = ueSceneMap.projection.project(L.latLng(lat,lon));
  return half>0 && Math.abs(p.x)+half<=ueSceneMap.width/2+0.01 &&
                   Math.abs(p.y)+half<=ueSceneMap.height/2+0.01;
}
function renderUeSceneBoundary(){
  const sceneName = document.getElementById('map_scene_name');
  const lon = num(document.getElementById('s_lon').value,116.397);
  const lat = num(document.getElementById('s_lat').value,39.909);
  const desiredSceneId=sceneIdFromCenter(lon,lat);
  if(desiredSceneId!==ueSceneId){ loadUeScene(desiredSceneId,true); return; }
  const physicalScene=UE_SCENES[ueSceneId];
  const preset = [...document.querySelectorAll('#s_preset option[data-lon]')]
    .find(option=>Math.abs(+option.dataset.lon-lon)<0.00001 && Math.abs(+option.dataset.lat-lat)<0.00001);
  sceneName.textContent = preset ? (preset.dataset.scene ? physicalScene.name.replace(/ \d+ km × \d+ km$/,'') : preset.dataset.nm) : '当前想定';
  sceneName.title = sceneName.textContent+' · '+document.getElementById('s_area').value+' km';
  const status = document.getElementById('map_scene_status');
  status.textContent = !ueSceneMap ? '道路地图｜物理场景的对应信息暂不可用，可继续布设' :
    document.getElementById('s_coordbase').value!=='WGS84' ? '道路地图｜使用真实地理坐标后可对应物理场景' :
    isUeSceneCompatible() ? physicalScene.name+'｜蓝色虚线为物理世界对应范围' :
    '道路地图｜物理世界对应 '+physicalScene.name+' 区域';
  if(!ueSceneMap || document.getElementById('s_coordbase').value!=='WGS84') return;
  // Sample the four local-metre edges; do not move or stretch the UE footprint
  // when the scenario centre or area changes.
  const w=ueSceneMap.width/2, h=ueSceneMap.height/2, points=[];
  const corners=[[-w,h],[w,h],[w,-h],[-w,-h]];
  for(let edge=0;edge<4;edge++){
    const a=corners[edge], b=corners[(edge+1)%4];
    for(let i=0;i<16;i++){
      points.push(ueSceneMap.projection.unproject(L.point(a[0]+(b[0]-a[0])*i/16,a[1]+(b[1]-a[1])*i/16)));
    }
  }
  L.polygon(points,{color:'#2563eb',weight:2,dashArray:'7 6',fill:false,interactive:false}).addTo(mapLayers);
}
function updateUeCorrespondence(ll){
  if(ll) lastMapPoint = L.latLng(ll.lat,ll.lng);
  const marker = document.getElementById('ue_compare_location');
  const text = document.getElementById('ue_compare_status');
  marker.hidden = true;
  if(!ueSceneMap || !lastMapPoint){ text.textContent='物理场景的对应信息暂不可用。'; return; }
  if(document.getElementById('s_coordbase').value!=='WGS84'){
    text.textContent='请先将想定的坐标基准设为真实地理坐标，再查看对应位置。'; return;
  }
  const p=ueSceneMap.projection.project(lastMapPoint);
  const x=0.5+p.x/ueSceneMap.width, y=0.5-p.y/ueSceneMap.height;
  const position=lastMapPoint.lng.toFixed(5)+', '+lastMapPoint.lat.toFixed(5);
  if(x<0 || x>1 || y<0 || y>1){ text.textContent='地图选中位置 '+position+'，超出当前物理场景范围。'; return; }
  marker.style.left=(x*100)+'%'; marker.style.top=(y*100)+'%'; marker.hidden=false;
  text.textContent='地图选中位置：'+position+'｜'+UE_SCENES[ueSceneId].name;
}
function openUeCompare(){
  updateUeCorrespondence();
  document.getElementById('ue_compare').showModal();
}
function fitMap(){
  if(!map) return;
  const c = [num(document.getElementById('s_lon').value,116.397),
             num(document.getElementById('s_lat').value,39.909)];
  const km = num(document.getElementById('s_area').value,10);
  const toolbar = document.getElementById('map_toolbar');
  const framing = {animate:false,paddingTopLeft:[24,toolbar.offsetTop+toolbar.offsetHeight+16],paddingBottomRight:[24,100]};
  if(isUeSceneCompatible()){
    const p = ueSceneMap.projection.project(L.latLng(c[1],c[0])), half = km*500;
    const nw = ueSceneMap.projection.unproject(L.point(p.x-half,p.y+half));
    const se = ueSceneMap.projection.unproject(L.point(p.x+half,p.y-half));
    map.fitBounds(L.latLngBounds(nw,se), framing);
    return;
  }
  const dLat = km/2/111.32, dLon = dLat/Math.max(0.3, Math.cos(c[1]*Math.PI/180));
  // animate:false —— 跨城市跳转时不要逐级缩放动画，否则中间每一级都要现拉瓦片，
  // 看着就是"半天不出图"。直接跳到目标层级，只请求最终那 30 块。
  map.fitBounds([[c[1]-dLat, c[0]-dLon],[c[1]+dLat, c[0]+dLon]], framing);
}
function renderMap(){
  if(!map) return;
  updateMapPlaceUi();
  // 场景中心/范围变了才重新取景，避免每次输入都跳动
  const key = document.getElementById('s_lon').value+'|'+document.getElementById('s_lat').value+'|'+
              document.getElementById('s_area').value+'|'+document.getElementById('s_coordbase').value;
  if(key !== lastMapKey){ lastMapKey = key; fitMap(); }
  mapLayers.clearLayers();
  renderUeSceneBoundary();
  const showRange = document.getElementById('show_range').checked;

  // 探测范围圈 + 传感器圆点（可拖动）
  state.sensors.forEach((s,i)=>{
    const lib = LIB[s.model] || {kind:s.kind, model:s.model, perf:{range_km:5}};
    const color = KIND_COLOR[lib.kind] || '#334155';
    if(showRange && lib.perf && lib.perf.range_km){
      L.circle([s.position[1], s.position[0]],
               {radius: lib.perf.range_km*1000, color:color, weight:1, fillOpacity:0.05}).addTo(mapLayers);
    }
    const m = L.marker([s.position[1], s.position[0]], {draggable:true, icon:kindIcon(lib.kind)}).addTo(mapLayers);
    // 标签按序号轮流朝四个方向外扩，避免多台传感器聚在一起时标签互相压盖
    const _dir = ['top','right','bottom','left'][i % 4];
    const _off = {top:[0,-12], right:[16,0], bottom:[0,14], left:[-16,0]}[_dir];
    m.bindTooltip(s.name, {permanent:true, direction:_dir, offset:_off, className:'senslbl'});
    m.bindPopup('<b>'+s.name+'</b><br>'+(lib.model||'')+'<br>探测 '+((lib.perf&&lib.perf.range_km)||'?')+
                ' km<div class="map-popup-actions"><button onclick="openSensorEdit('+i+')">修改</button>'+
                '<button onclick="delSensor('+i+')">删除</button></div>');
    m.on('click',()=>updateUeCorrespondence(m.getLatLng()));
    m.on('dragend', function(e){
      if(running){ renderMap(); return; }
      const ll = e.target.getLatLng();
      updateUeCorrespondence(ll);
      setS(i, 'position', [round5(ll.lng), round5(ll.lat), centerAlt()]);
    });
  });

  // 主控中心（五角星，可拖动）
  const cc = L.marker([num(document.getElementById('c_lat').value,39.909),
                       num(document.getElementById('c_lon').value,116.397)],
                      {draggable:true, icon:L.divIcon({className:'', iconSize:[18,18],
                        html:'<div style="font-size:16px;color:#b45309;text-shadow:0 0 3px #fff">★</div>'})})
             .addTo(mapLayers);
  cc.bindTooltip('主控中心', {permanent:true, direction:'top', offset:[0,-8], className:'senslbl'});
  cc.on('click',()=>updateUeCorrespondence(cc.getLatLng()));
  cc.on('dragend', function(e){
    if(running){ renderMap(); return; }
    const ll = e.target.getLatLng();
    updateUeCorrespondence(ll);
    document.getElementById('c_lon').value = round5(ll.lng);
    document.getElementById('c_lat').value = round5(ll.lat);
    render();
  });

  // 目标航迹：虚线 + 可拖动航点 + 起点图标（老师 10-29：航点画上去、可拖动、要目标图标）
  state.targets.forEach((t,i)=>{
    if(UI_MODE === 'police') return;   // 公安版：目标是现场传感器实时接入的，地图上不画仿真航迹
    const wp = parseWpText(t._wpText);
    if(wp.length < 1) return;
    const latlngs = wp.map(w=>[w[1], w[0]]);
    const smooth = catmullRom3(wp, 14);
    if(smooth.length > 1)
      L.polyline(smooth.map(q=>[q[1], q[0]]), {color:'#b91c1c', weight:2, opacity:.9}).addTo(mapLayers);
    latlngs.forEach((p,k)=>{
      const wm = L.marker(p, {draggable:true, icon:L.divIcon({className:'', iconSize:[10,10],
        html:'<div style="width:8px;height:8px;border-radius:50%;background:#fff;border:2px solid #b91c1c"></div>'})}).addTo(mapLayers);
      wm.bindTooltip('航点'+(k+1)+'（拖动调整）', {direction:'top'});
      wm.on('click',()=>updateUeCorrespondence(wm.getLatLng()));
      wm.on('dragend', function(e){
        if(running){ renderMap(); return; }
        const ll = e.target.getLatLng();
        updateUeCorrespondence(ll);
        const lines = (t._wpText||'').trim().split('\n').filter(x=>x.trim());
        if(lines[k]!==undefined){
          const alt = (lines[k].split(',')[2]||'300').trim();
          lines[k] = round5(ll.lng)+', '+round5(ll.lat)+', '+alt;
          t._wpText = lines.join('\n');
          render();
        }
      });
    });
    const lab = L.marker(latlngs[0], {icon:tgtIcon(t)}).addTo(mapLayers);
    lab.bindTooltip('目标'+(t.id||i+1)+' '+t.name+' · '+t.speed_mps+'m/s',
                    {permanent:true, direction:'top', offset:[0,-12], className:'tgtlbl'});
    lab.bindPopup('<b>'+t.name+'</b><br>'+wp.length+' 个航点'+
      '<div class="map-popup-actions"><button onclick="openTargetEdit('+i+')">修改</button>'+
      '<button onclick="setWpAdd('+i+')">地图加航点</button>'+
      '<button onclick="delTarget('+i+')">删除</button></div>');
    lab.on('click',()=>updateUeCorrespondence(lab.getLatLng()));
  });

  // 统计行
  const n = {}; ['active_radar','passive_radar','optical','acoustic'].forEach(k=>n[k]=0);
  state.sensors.forEach(s=>{ const l=LIB[s.model]; if(l) n[l.kind]++; });
  document.getElementById('map_stats').textContent =
    '已布设 '+state.sensors.length+' 台（主动 '+n.active_radar+' / 被动 '+n.passive_radar+
    ' / 光学 '+n.optical+' / 声学 '+n.acoustic+'）｜ 目标 '+state.targets.length+' 组';
}
function round5(v){ return Math.round(v*1e5)/1e5; }
function initMapPlaceSelect(){
  const select = document.getElementById('map_place_kind');
  const previous = select.value;
  select.replaceChildren();
  for(const [kind,label] of Object.entries(KIND_CN)){
    const group = document.createElement('optgroup'); group.label = label;
    for(const [key,lib] of Object.entries(LIB)){
      if(lib.kind===kind) group.appendChild(new Option(lib.model,'sensor:'+key));
    }
    if(group.children.length) select.appendChild(group);
  }
  if(!isPolice()){
    const group = document.createElement('optgroup'); group.label = '飞行目标';
    for(const name of Object.keys(PRESET)){
      group.appendChild(new Option(name==='无人机' ? '四旋翼无人机' : name,'target:'+name));
    }
    group.appendChild(new Option('无人机编队（5架）','swarm:无人机'));
    select.appendChild(group);
  }
  const group = document.createElement('optgroup'); group.label = '其他';
  group.appendChild(new Option('主控中心','command:center')); select.appendChild(group);
  if([...select.options].some(o=>o.value===previous)) select.value = previous;
  updateMapPlaceUi();
}
function onMapPlaceChange(){
  wpAddTarget = null; wpAutoEndId = null;
  const value = document.getElementById('map_place_kind').value;
  if(value.startsWith('sensor:')){
    const key = value.slice(7);
    if(LIB[key]) showKind(LIB[key].kind,key);
  }
  updateMapPlaceUi();
}
function updateMapPlaceUi(){
  const select = document.getElementById('map_place_kind');
  const value = select.value;
  const drawing = wpAddTarget!==null && !!state.targets[wpAddTarget];
  const button = document.getElementById('btn_place');
  button.textContent = placeMode ? '结束布设' : '开始布设';
  button.setAttribute('aria-pressed', String(placeMode));
  button.disabled = running || !value;
  select.disabled = running;
  document.getElementById('map_target_alt').disabled = running;
  document.getElementById('map_alt_wrap').hidden = !value.startsWith('target:') && !value.startsWith('swarm:');
  document.getElementById('btn_waypoints_done').hidden = !drawing;
  const label = select.selectedOptions[0]?.textContent || '';
  document.getElementById('map_place_hint').textContent = drawing ?
    '正在为「'+state.targets[wpAddTarget].name+'」绘制航迹：点击地图添加航点，点击“完成航点”或按 Esc 结束。' :
    placeMode ? '点击地图布设「'+label+'」；可拖动位置，点击图标修改参数。按 Esc 结束。' :
    '选择布设对象，点击“开始布设”后在地图上落点；点击图标修改参数，图标和航点可拖动。';
  document.getElementById('map').classList.toggle('place-on', placeMode || drawing);
  document.getElementById('map_place_hint').classList.toggle('drawing', placeMode || drawing);
}
function togglePlace(){
  if(running) return;
  wpAddTarget = null; wpAutoEndId = null;
  placeMode = !placeMode;
  if(placeMode) closeEditorPanel();
  updateMapPlaceUi();
}
function finishMapWaypoints(){
  wpAddTarget = null; wpAutoEndId = null; placeMode = false;
  renderMap();
}
function onMapClick(e){
  if(running) return;
  updateUeCorrespondence(e.latlng);
  if(wpAddTarget !== null){
    const t = state.targets[wpAddTarget];
    if(!t) { finishMapWaypoints(); return; }
    const lines = (t._wpText||'').trim().split('\n').filter(x=>x.trim());
    const alt = lines.length ? (lines[0].split(',')[2]||'300').trim() : '300';
    if(wpAutoEndId===t._id){ lines.splice(1); wpAutoEndId=null; }
    lines.push(round5(e.latlng.lng)+', '+round5(e.latlng.lat)+', '+alt);
    t._wpText = lines.join('\n');
    log('航点 '+lines.length+' 个：'+t.name);
    render();
    return;
  }
  if(!placeMode) return;
  const value = document.getElementById('map_place_kind').value;
  const split = value.indexOf(':'), kind = value.slice(0,split), key = value.slice(split+1);
  const lon = round5(e.latlng.lng), lat = round5(e.latlng.lat);
  if(kind==='sensor' && LIB[key]){
    addSensor(key, {position:[lon,lat,centerAlt()], _ground:true});
    log('已在地图布设 '+LIB[key].model+'：'+lon+', '+lat);
  }else if((kind==='target' || kind==='swarm') && PRESET[key] && !isPolice()){
    const altInput = document.getElementById('map_target_alt');
    const alt = Number(altInput.value);
    if(!altInput.value.trim() || !Number.isFinite(alt)){
      log('请填写有效的目标海拔。'); altInput.focus(); return;
    }
    // Start with a valid 100 m route towards the scenario centre. The next
    // map click replaces that provisional endpoint, then subsequent clicks append.
    const centerLat = num(document.getElementById('s_lat').value,39.909);
    const delta = (lat>centerLat ? -1 : 1)*0.1/111.32;
    const preset = {_wpText:[[lon,lat,alt],[lon,round5(lat+delta),alt]].map(w=>w.join(', ')).join('\n')};
    if(kind==='swarm') Object.assign(preset, {_count:5,name:'无人机编队',team:1,_spacing_m:50,speed_mps:22});
    addTarget(key,preset);
    wpAddTarget = state.targets.length-1;
    wpAutoEndId = state.targets[wpAddTarget]._id;
    placeMode = false;
    render();
    log('已布设 '+state.targets[wpAddTarget].name+'，继续点击地图绘制航迹，或点击“完成航点”保留默认直线航迹。');
  }else if(kind==='command'){
    document.getElementById('c_lon').value = lon;
    document.getElementById('c_lat').value = lat;
    render(); log('已移动主控中心：'+lon+', '+lat);
  }
}

/* ======================== ⑥ 库管理（11-06 老师：地图库 / 传感器库 / 目标库） ======================== */
function renderLibrary(){
  const lib = document.getElementById('lib_table');
  if(!lib) return;

  const keys = Object.keys(LIB || {});
  const cnt = document.getElementById('lib_cnt');
  if(cnt) cnt.textContent = keys.length;
  const ver = document.getElementById('lib_ver');
  if(ver) ver.textContent = LIBVER || '-';
  lib.innerHTML = '<div class="lrow lhead"><span>型号 / 库键</span><span>类型</span>' +
      '<span>作用距离</span><span>方位精度</span><span>俯仰精度</span><span>来源</span></div>' +
    keys.map(k=>{
      const l = LIB[k] || {}, pf = l.perf || {};
      return '<div class="lrow"><span><b>' + (l.model || k) + '</b> <i class="lk">' + k + '</i></span>' +
        '<span>' + (KIND_CN[l.kind] || l.kind || '-') + '</span>' +
        '<span>' + (pf.range_km == null ? '-' : pf.range_km + ' km') + '</span>' +
        '<span>' + (pf.sigma_az_deg == null ? '-' : pf.sigma_az_deg + '°') + '</span>' +
        '<span>' + (pf.sigma_el_deg == null ? '-' : pf.sigma_el_deg + '°') + '</span>' +
        '<span class="lk">' + (l.source || '-') + '</span></div>';
    }).join('') || '<div class="muted">库里没有型号</div>';

  const box = document.getElementById('tgt_table');
  if(box){
    const names = Object.keys(PRESET || {});
    box.innerHTML = '<div class="lrow lhead"><span>目标</span><span>型号</span>' +
        '<span>RCS</span><span>速度</span><span>威胁</span><span>用途</span></div>' +
      names.map(n=>{
        const p = PRESET[n] || {};
        return '<div class="lrow"><span><b>' + n + '</b></span><span>' + (p.model || '-') + '</span>' +
          '<span>' + (p.rcs_m2 == null ? '-' : p.rcs_m2 + ' m²') + '</span>' +
          '<span>' + (p.speed_mps == null ? '-' : p.speed_mps + ' m/s') + '</span>' +
          '<span>' + (p.grade || '-') + '</span><span>' + (p.func || '-') + '</span></div>';
      }).join('') || '<div class="muted">目标库为空</div>';
  }
  refreshMapLib();
}

async function refreshMapLib(){
  const box = document.getElementById('map_lib_stats');
  if(!box) return;
  try{
    const j = await (await fetch('/api/tile_cache')).json();
    box.innerHTML = '本地已缓存 <b>' + j.count + '</b> 块瓦片，约 <b>' + j.mb +
      ' MB</b>。下过的地方断网也能显示，没下过的第一次要联网。';
    updateTileStats(j.count, j.mb);
  }catch(e){
    box.textContent = '读取缓存信息失败：' + e;
  }
}

/* ---- 按经纬度范围预下载（老师 11-06：不用先浏览一遍，直接指定范围缓存） ---- */
function openPreModal(){
  const m = document.getElementById('pre_modal');
  if(m) m.style.display = '';
  const hint = document.getElementById('pre_hint');
  if(hint) hint.textContent = '';
  const lon = document.getElementById('pre_lon');
  if(lon && !lon.value) preFillCurrent();
}
function closePreModal(){
  const m = document.getElementById('pre_modal');
  if(m) m.style.display = 'none';
}
function preFillCurrent(){
  document.getElementById('pre_lon').value  = document.getElementById('s_lon').value;
  document.getElementById('pre_lat').value  = document.getElementById('s_lat').value;
  document.getElementById('pre_area').value = document.getElementById('s_area').value;
}
async function doPrefetchArea(){
  const btn = document.getElementById('pre_go');
  const hint = document.getElementById('pre_hint');
  const lon  = num(document.getElementById('pre_lon').value, 116.397);
  const lat  = num(document.getElementById('pre_lat').value, 39.909);
  const area = Math.max(1, Math.min(200, num(document.getElementById('pre_area').value, 10)));
  btn.disabled = true; btn.textContent = '⏳ 下载中…';
  hint.textContent = '正在下载，范围越大越慢（最多约 5000 块），请稍等…';
  try{
    const rep = await post('/api/tile_prefetch', roadTileArea(lon,lat,area));
    if(rep.ok){
      hint.textContent = '完成：新下载 ' + rep.downloaded + ' 块，已有缓存 ' + rep.cached +
        ' 块，失败 ' + rep.failed + ' 块，覆盖第 ' + (rep.zooms || []).join('/') + ' 级。';
      log('🗺️ 区域预下载完成：(' + lon.toFixed(4) + ', ' + lat.toFixed(4) + ') 范围 ' + area +
          ' km，新下载 ' + rep.downloaded + ' 块，本地共 ' + rep.cache_count + ' 块 / ' + rep.cache_mb + ' MB');
      updateTileStats(rep.cache_count, rep.cache_mb);
      refreshMapLib();
    } else {
      hint.textContent = '失败：' + (rep.msg || '未知原因');
    }
  }catch(e){
    hint.textContent = '请求失败：' + e;
  }
  btn.disabled = false; btn.textContent = '开始下载';
}

/* 预下载当前区域的地图瓦片到本地（老师 10-29：预加载，不用每次重新下载） */
function roadTileArea(lon,lat,area){
  const p=wgs84ToGcj02(L.latLng(lat,lon));
  // The cache API indexes native road tiles. Include a small margin for the
  // changing display offset along the edges of the requested WGS84 region.
  return {lon:p.lng,lat:p.lat,area_km:Math.min(200,area*1.02)};
}
async function prefetchTiles(){
  const btn = document.getElementById('btn_prefetch');
  btn.disabled = true; btn.textContent = '⏳ 正在下载…';
  try{
    const rep = await post('/api/tile_prefetch', roadTileArea(
      num(document.getElementById('s_lon').value,116.397),
      num(document.getElementById('s_lat').value,39.909),
      num(document.getElementById('s_area').value,10)));
    if(rep.ok){
      log('🗺️ 瓦片预下载完成：新下载 '+rep.downloaded+' 块（已有缓存 '+rep.cached+
          ' 块，失败 '+rep.failed+'），覆盖第 '+rep.zooms.join('/')+' 级。'+
          '这片区域今后拖动/缩放直接读本地，断网也能显示。');
    } else { log('❌ 预下载失败：'+rep.msg); }
    updateTileStats(rep.cache_count, rep.cache_mb);
  }catch(e){ log('❌ 预下载请求失败：'+e); }
  btn.disabled = false; btn.textContent = '⬇ 预下载当前区域瓦片';
}
function updateTileStats(count, mb){
  if(count===undefined) return;
  document.getElementById('map_stats').textContent =
    (document.getElementById('map_stats').textContent.split('｜')[0]) +
    '｜ 本地瓦片缓存 '+count+' 块 / '+mb+' MB';
}

/* ============================ 构造成 simStart 结构 ============================ */
function num(v, d){ const n=parseFloat(v); return isNaN(n)? d : n; }
function sensorsOut(){
  const arr=[]; let autoId=1;
  state.sensors.forEach(s=>{
    const lib = LIB[s.model] || {perf:{}, kind:'active_radar'};
    const o = Object.assign({}, lib.perf);        // 性能参数来自库（固定的）
    o.id = String(s.id!==undefined? s.id : autoId++);
    o.kind = lib.kind;
    o.name = s.name;
    o.position = s.position;
    o.boresight_az_deg = +s.boresight_az_deg || 0;
    o.boresight_el_deg = +s.boresight_el_deg || 0;
    o.sensor_model = s.model;                     // 引用库表 key（布设表→库表）
    o.algorithm = s.algorithm || "";              // 处理算法（给算法组留接口）
    if(s.access && s.access.proto && s.access.proto !== "sim") o.access = s.access;
    if(s._ground) o.mount = "ground";             // 贴地标记
    arr.push(o);
  });
  return arr;
}
function targetsOut(){
  const arr=[]; let id=0;
  state.targets.forEach(t=>{
    const wp = t._wpText.trim().split('\n').filter(x=>x.trim())
                 .map(l=>l.split(',').map(x=>parseFloat(x.trim())))
                 .filter(w=>w.length===3 && w.every(x=>!isNaN(x)));
    if(!wp.length) return;
    const cnt = Math.max(1, Math.round(num(t._count,1)));
    for(let k=0;k<cnt;k++){
      id++;
      const off = k * num(t._spacing_m,50) / 111320.0;
      const wpk = wp.map(w=>[w[0], w[1]+off, w[2]]);
      arr.push({
        id: id, name: t.name, model: t.model, class_cn: t.class_cn, team: t.team||0,
        rcs_m2: num(t.rcs_m2,0.05), rcs_sigma: num(t.rcs_sigma,0.01),
        speed_mps: num(t.speed_mps,25), max_accel: num(t.max_accel,4),
        start_offset_s: num(t.start_offset_s,0) + k*2.0,
        emitter: t.emitter, acoustic: t.acoustic, optical: t.optical, threat: t.threat,
        waypoints: wpk
      });
    }
  });
  return arr;
}
function buildScene(){
  return {
    scene:{
      projectname: (document.getElementById('s_name').value||'demo_scene').trim(),
      name: (document.getElementById('s_name').value||'demo').trim(),
      description: document.getElementById('s_desc').value.trim(),
      batch: String(document.getElementById('s_batch').value||'0'),
      coordinate_base: document.getElementById('s_coordbase').value,
      data_source: (document.getElementById('s_datasource')||{value:'sim'}).value,
      area_km: num(document.getElementById('s_area').value, 10),
      center: [num(document.getElementById('s_lon').value,116.397),
               num(document.getElementById('s_lat').value,39.909),
               num(document.getElementById('s_alt').value,50)],
      start_time: document.getElementById('s_time').value.trim() || "20261014090000000",
      duration_s: Math.round(num(document.getElementById('s_dur').value,60)),
      step_ms: Math.round(num(document.getElementById('s_step').value,1000)),
      coordinate: "WGS84",
      map_provider: "amap",
      command_center: {
        position: [num(document.getElementById('c_lon').value,116.397),
                   num(document.getElementById('c_lat').value,39.909)],
        comms: document.getElementById('c_comms').value,
        bandwidth_mbps: num(document.getElementById('c_bw').value, 100),
        note: "仿真理想化元素，后续接时间同步"
      },
      sensor_library_version: LIBVER,
      fusion_algorithm: state.fusion,
      targets: targetsOut(),
      sensors: sensorsOut()
    }
  };
}

/* ============================ 渲染 ============================ */
function specLine(s){
  const lib = LIB[s.model]; if(!lib) return "";
  const p = lib.perf;
  let t = "距离 " + p.range_km + "km ｜ 方位误差 " + p.sigma_az_deg + "° ｜ 距离误差 " +
          p.sigma_range_m + "m ｜ " + p.update_hz + "Hz ｜ 视场 " + p.fov_az_deg + "°×" + p.fov_el_deg + "°";
  return '<div class="spec">' + t + '</div>';
}
const PROTO_CN = {sim:"本地仿真", udp:"UDP", tcp:"TCP", rtsp:"RTSP"};
function accessText(s){
  const a = s.access || {};
  if(!a.proto || a.proto === "sim") return "本地仿真";
  return PROTO_CN[a.proto] + " " + (a.addr || "") + (a.port ? ":" + a.port : "");
}

function render(){
  // 传感器列表（只显示当前类型小页签下的）
  const shown = state.sensors.map((s,i)=>({s,i})).filter(x=>{
    const lib = LIB[x.s.model]; return lib && lib.kind === curKind;
  });
  const sl = shown.map(({s,i})=>{
    const lib = LIB[s.model] || {model:s.model, kind:s.kind, directional:false};
    const pos = s.position[0].toFixed(5)+', '+s.position[1].toFixed(5);
    const hgt = s._ground ? '贴地' : ((+s.position[2]).toFixed(0)+' m');
    const brg = lib.directional ? (' ｜ 方位 '+(s.boresight_az_deg||0)+'°/'+(s.boresight_el_deg||0)+'°') : '';
    return '<div class="item">'+
      '<div class="head"><span><span class="tag '+KIND_CLS[lib.kind]+'">'+KIND_CN[lib.kind]+'</span>'+
        '<b style="margin-left:6px">'+(i+1)+'. '+s.name+'</b></span>'+
        '<span><button class="ghost" style="color:#1e3a5f;border-color:#cbd5e1;background:#fff" onclick="openSensorEdit('+i+')">修改</button> '+
        '<button class="ghost" onclick="delSensor('+i+')">删除</button></span></div>'+
      '<div class="spec">'+pos+' ｜ '+hgt+brg+' ｜ 接入 '+accessText(s)+
        (s.algorithm?' ｜ '+s.algorithm:'')+'</div>'+
      specLine(s)+
    '</div>';
  }).join('') || '<div class="muted">无</div>';
  document.getElementById('sensors').innerHTML = sl;

  // 目标列表（条目式：一行关键信息 + 修改弹窗）
  document.getElementById('targets').innerHTML = state.targets.map((t,i)=>{
    const n = (+t._count||1);
    const cnt = n>1 ? ('编队 '+n+' 架') : '单架';
    const wpn = (t._wpText||'').split('\n').filter(x=>x.trim()).length;
    const disp = t._disp || '';
    const dspTag = (isPolice() && disp)
      ? '<span class="dsp'+(disp==='已处置'?' done':(disp==='已核查'?' mid':''))+'">'+disp+'</span>' : '';
    const dispBtn = isPolice()
      ? '<button class="ghost" onclick="disposeTarget('+i+')">处置</button> ' : '';
    return '<div class="item">'+
      '<div class="head"><span><span class="tag">'+tgtEmoji(t)+' '+t._type+'</span>'+
        '<b style="margin-left:6px">'+(i+1)+'. '+t.name+'</b>'+dspTag+'</span>'+
        '<span>'+dispBtn+
        '<button class="ghost" style="color:#1e3a5f;border-color:#cbd5e1;background:#fff" onclick="openTargetEdit('+i+')">修改</button> '+
        '<button class="ghost" onclick="delTarget('+i+')">删除</button></span></div>'+
      '<div class="spec">'+t.model+' ｜ '+cnt+' ｜ '+t.speed_mps+' m/s ｜ RCS '+t.rcs_m2+
        ' m² ｜ 航点 '+wpn+(wpAddTarget===i?' ｜ <b style="color:#1e3a5f">加航点中</b>':'')+'</div>'+
    '</div>';
  }).join('') || '<div class="muted">无</div>';

  // 算法配置（按类型小页签过滤，老师 10-29：与传感器布设页一致）
  const algoShown = state.sensors.map((s,i)=>({s,i})).filter(x=>{
    const lib = LIB[x.s.model]; return lib && lib.kind === curAlgoKind;
  });
  document.getElementById('algo_list').innerHTML = algoShown.map(({s,i})=>{
    const lib = LIB[s.model] || {kind:s.kind, model:s.model};
    const opts = (ALGO[lib.kind]||[]).map(a=>'<option '+(a===s.algorithm?'selected':'')+'>'+a+'</option>').join('');
    return '<div class="row"><span style="min-width:260px"><span class="tag '+KIND_CLS[lib.kind]+'">'+KIND_CN[lib.kind]+'</span> '+s.name+'</span>'+
      '<label>算法<select onchange="setS('+i+',\'algorithm\',this.value)">'+opts+'</select></label></div>';
  }).join('') || '<div class="muted">无</div>';

  renderJson();
  renderMap();
}
function renderJson(){
  const el = document.getElementById('json');
  if(el) el.value = JSON.stringify(buildScene(), null, 2);
}
function log(s){
  document.getElementById('log').textContent = s;
  document.getElementById('activity_text').textContent = String(s).split('\n')[0];
  document.querySelector('.map-activity').title = '查看运行日志\n'+s;
}

/* ============================ 锁定（运行中） ============================ */
function setRunning(r){
  running = r;
  document.body.classList.toggle('locked', r);
  document.getElementById('btn_run').disabled = r;
  document.getElementById('btn_save').disabled = r;
  document.getElementById('btn_place').disabled = r;
  document.getElementById('btn_prefetch').disabled = r;
  if(r){ placeMode = false; wpAddTarget = null; wpAutoEndId = null; }
  updateMapPlaceUi();
}

/* ============================ 传感器库 / 弹窗 / 概览 ============================ */
function initLibSelect(){
  // 型号下拉框：只列当前类型小页签的型号
  const sel = document.getElementById('model_pick');
  const keys = Object.keys(LIB).filter(k=>LIB[k].kind === curKind);
  sel.innerHTML = keys.map(k=>"<option value='"+k+"'>"+LIB[k].model+"</option>").join('');
  initMapPlaceSelect();
}
document.getElementById('model_pick').addEventListener('change', function(){
  document.getElementById('map_place_kind').value = 'sensor:'+this.value;
  onMapPlaceChange();
});
function buildLibTable(){
  const order = {active_radar:0, passive_radar:1, optical:2, acoustic:3};
  const keys = Object.keys(LIB).sort((a,b)=>order[LIB[a].kind]-order[LIB[b].kind]);
  document.getElementById('lib_ver').textContent = LIBVER;
  document.getElementById('lib_table').innerHTML = keys.map(k=>{
    const l = LIB[k], p = l.perf;
    const perf = "探测距离 <b>"+p.range_km+"km</b> ｜ 方位误差 <b>"+p.sigma_az_deg+"°</b> ｜ " +
                 "距离误差 <b>"+p.sigma_range_m+"m</b> ｜ 更新率 <b>"+p.update_hz+"Hz</b> ｜ " +
                 "视场 <b>"+p.fov_az_deg+"°×"+p.fov_el_deg+"°</b>" +
                 (l.directional ? " ｜ 有向（布设需给探测方向）" : " ｜ 全向");
    return "<div class='item'><div class='head'><span>"+
      "<span class='tag "+KIND_CLS[l.kind]+"'>"+KIND_CN[l.kind]+"</span>"+
      "<b style='margin-left:6px'>"+l.model+"</b>"+
      "<span class='muted' style='margin-left:8px'>库键: "+k+(l._user?"（自定义）":"")+"</span></span>"+
      "<span>"+
      (l._user?"<button class='ghost' onclick='delLibModel(\""+k+"\")'>删除</button> ":"")+
      "<button onclick='addSensor(\""+k+"\");closeLibModal();showKind(\""+l.kind+"\")'>+ 布设一台</button></span></div>"+
      "<div class='muted'>"+l.summary+"</div>"+
      "<div class='spec' style='margin-top:6px'>"+perf+"<br>参数来源："+l.source+"</div></div>";
  }).join('');
}
async function reloadLib(){
  const r = await fetch('/api/library'); const j = await r.json();
  LIB = j.library; ALGO = j.algorithms; FUSION = j.fusion; LIBVER = j.version;
  try { const tl = await (await fetch('/api/target_library')).json();
        Object.assign(PRESET, tl.targets || {}); } catch(e){}
}
async function addLibModel(){
  const v = id => document.getElementById(id).value.trim();
  const body = { key: v('m_key'), model: v('m_model'), kind: document.getElementById('m_kind').value,
    range_km: +v('m_range')||10, fov_az_deg: +v('m_fova')||360, fov_el_deg: +v('m_fove')||45,
    sigma_az_deg: +v('m_siga')||0.4, sigma_el_deg: +v('m_sige')||0.4, sigma_range_m: +v('m_sigrr')||5,
    update_hz: +v('m_hz')||1, directional: document.getElementById('m_dir').checked,
    summary: v('m_summary')||"界面手工新增型号", source: v('m_source')||"界面录入（待核实）" };
  if(!body.key || !body.model){ log("❌ 库键和型号名称都要填。"); return; }
  const rep = await post('/api/library_add', body);
  if(rep.ok){
    await reloadLib(); buildLibTable(); initLibSelect();
    log("已新增型号 "+body.model);
  } else { log("失败："+rep.msg); }
}
async function delLibModel(key){
  const rep = await post('/api/library_del', {key: key});
  if(rep.ok){ await reloadLib(); buildLibTable(); initLibSelect(); log("已从库中删除 "+key); }
  else log("❌ 删除失败："+rep.msg);
}
function openLibModal(){ buildLibTable(); document.getElementById('lib_modal').style.display=''; }
function closeLibModal(){ document.getElementById('lib_modal').style.display='none'; }

async function applyScenePreset(o){
  if(!o || !o.dataset.lon) return;
  placeMode = false; wpAddTarget = null; wpAutoEndId = null;
  document.getElementById('s_lon').value=o.dataset.lon;
  document.getElementById('s_lat').value=o.dataset.lat;
  document.getElementById('s_alt').value=o.dataset.alt;
  document.getElementById('s_area').value=o.dataset.area;
  await loadUeScene(o.dataset.scene||sceneIdFromCenter(o.dataset.lon,o.dataset.lat),true);
  updateUeCorrespondence(L.latLng(+o.dataset.lat,+o.dataset.lon));
  document.getElementById('s_name').value = 'scene_' + (o.dataset.nm||'demo');
  state.sensors=[]; state.targets=[]; sid=0; tid=0;
  addSensor('radar_near'); addEsmNet(); addSensor('eo_tracker'); addSensor('acoustic_array');
  const lon=+o.dataset.lon, lat=+o.dataset.lat;
  addTarget('无人机', {_wpText:[[lon-0.01,lat-0.008,300],[lon-0.01,lat+0.010,300],
                                [lon+0.010,lat+0.010,300],[lon+0.010,lat-0.008,300]].map(w=>w.join(', ')).join('\n')});
  addTarget('巡飞弹');
  log("已套用【"+o.dataset.nm+"】预设：近程雷达 + 被动3站 + 光电 + 声学（均贴地）+ 2 个目标。");
}
document.getElementById('s_preset').addEventListener('change', async function(){
  const o=this.options[this.selectedIndex];
  if(!this.value){return;}
  await applyScenePreset(o);
});
window.addEventListener('storage', event=>{
  if(event.key!==PHYSICAL_SCENE_KEY || !UE_SCENES[event.newValue]) return;
  const select=document.getElementById('s_preset');
  const option=[...select.options].find(item=>item.dataset.scene===event.newValue);
  if(option && option!==select.options[select.selectedIndex]){
    select.value=option.value;
    applyScenePreset(option);
  }
});
['s_lon','s_lat','s_alt','s_area','s_dur','s_step','s_name','s_batch','s_time','s_desc',
 'c_lon','c_lat','c_bw','s_coordbase']
  .forEach(id=>document.getElementById(id).addEventListener('input', render));

/* ============================ 后端交互 ============================ */
async function post(url, body){
  const r = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  return await r.json();
}
function notifyScenario(type, name){
  if(window.parent===window) return;
  window.parent.postMessage({type, sceneName:name}, location.origin);
}
async function doSave(){
  const sc = buildScene();
  const rep = await post('/api/save', sc);
  if(!rep.ok){ log("❌ 保存失败\n"+rep.msg); return; }
  const sync = await post('/api/ue/sync', sc);
  const syncText = sync.ok
    ? (sync.state === 'queued' ? 'UE 已收到最新的光学与四旋翼布设' : '已准备好 UE 同步配置，启动 UE 后生效')
    : ('UE 同步提示：' + (sync.msg || '未连接'));
  log("✅ 想定已保存\n  YAML: "+rep.yaml_path+"\n  JSON: "+rep.json_path+"\n\n"+
      (rep.notes||[]).join("\n")+"\n\n"+syncText+"。");
  notifyScenario('scenario-changed', sc.scene.projectname);
  refreshScenList();
}
async function syncUeToAirSim(){
  const button=document.getElementById('btn_ue_sync'); button.disabled=true;
  try{
    const rep=await post('/api/ue/sync', buildScene());
    log(rep.ok ? ('✅ 已同步到 UE：光学 '+rep.sensor_count+' 台，四旋翼 '+rep.target_count+' 架'+
      (rep.skipped_target_ids?.length ? '\n未传入 UE 的目标：'+rep.skipped_target_ids.join(', ') : '')) : ('❌ UE 同步失败\n'+rep.msg));
  }catch(error){ log('❌ UE 同步失败\n'+error); }
  finally{ button.disabled=false; }
}
async function startPerceptionUe(){
  const button=document.getElementById('btn_ue_start'); button.disabled=true; button.textContent='启动中…';
  try{
    const sc=buildScene();
    const sync=await post('/api/ue/sync',sc);
    if(!sync.ok) throw new Error(sync.msg||'同步失败');
    const rep=await post('/api/ue/start',{mode:'perception',scene:sc.scene});
    log(rep.ok ? ('✅ 感知 UE 正在启动：光学 '+(rep.sensor_count||0)+' 台，四旋翼 '+(rep.target_count||0)+' 架'+
      (rep.skipped_target_ids?.length ? '\n未传入 UE 的目标：'+rep.skipped_target_ids.join(', ') : '')) : ('❌ 感知 UE 启动失败\n'+rep.msg));
  }catch(error){ log('❌ 感知 UE 启动失败\n'+error.message); }
  finally{ button.disabled=false; button.textContent='▶ 启动感知 UE'; }
}
async function doRun(){
  const name = document.getElementById('s_name').value.trim() || 'demo_scene';
  setRunning(true);
  log("⏳ 正在运行想定【"+name+"】…（运行中编辑已锁定）");
  try{
    const rep = await post('/api/run', {name: name});
    log(rep.ok ? ("✅ 想定运行完成\n\n"+rep.tail) : ("❌ 运行出错\n"+rep.tail));
    if(rep.ok){
      notifyScenario('generation-complete', rep.scene_name||name);
      /* 想定跑完，评估报表若已打开则自动刷新最新结果 */
      const frame = document.getElementById('eval_frame');
      if(frame && frame.hasAttribute('src')) frame.src = frame.dataset.src + '?t=' + Date.now();
    }
  }catch(e){
    log("❌ 请求失败：" + e);
  }
  setRunning(false);
}
async function doCheck(){
  const rep = await post('/api/check', buildScene());
  log(rep.ok ? ("✅ 结构自检通过\n\n"+rep.msg) : ("⚠️ 发现问题\n\n"+rep.msg));
}
async function doExportJson(){
  const sc = buildScene();
  const rep = await post('/api/export', sc);
  log("✅ 已导出：" + rep.path);
}
async function refreshScenList(){
  const r = await fetch('/api/scenarios'); const j = await r.json();
  const sel = document.getElementById('scen_list');
  sel.innerHTML = '<option value="">— 选择想定 —</option>' +
    (j.scenarios||[]).map(n=>'<option>'+n+'</option>').join('');
}
async function doLoad(){
  const name = document.getElementById('scen_list').value;
  if(!name){ log("请先选择一个想定。"); return; }
  const rep = await post('/api/load', {name: name});
  if(!rep.ok){ log("❌ 载入失败：" + rep.msg); return; }
  loadScene(rep.scene);
  notifyScenario('scenario-changed', name);
  log("✅ 已载入想定【"+name+"】。可修改后另存，或直接运行。");
}
function loadScene(sc){
  wpAddTarget = null; wpAutoEndId = null; placeMode = false;
  // 从保存的想定恢复界面状态
  document.getElementById('s_name').value = sc.projectname || 'demo_scene';
  document.getElementById('s_desc').value = sc.description || '';
  if(sc.center){
    document.getElementById('s_lon').value = sc.center[0];
    document.getElementById('s_lat').value = sc.center[1];
    document.getElementById('s_alt').value = sc.center[2];
    document.getElementById('s_area').value = sc.area_km || 10;
    const sceneId=sceneIdFromCenter(sc.center[0],sc.center[1]);
    const select=document.getElementById('s_preset');
    const option=[...select.options].find(item=>item.dataset.scene===sceneId);
    if(option) select.value=option.value;
    loadUeScene(sceneId,true);
    updateUeCorrespondence(L.latLng(sc.center[1],sc.center[0]));
  }
  document.getElementById('s_time').value = sc.start_time || '';
  document.getElementById('s_dur').value = sc.duration_s || 60;
  document.getElementById('s_step').value = sc.step_ms || 1000;
  document.getElementById('s_batch').value = sc.batch || 0;
  document.getElementById('s_coordbase').value = sc.coordinate_base || 'WGS84';
  if(sc.command_center){
    document.getElementById('c_lon').value = sc.command_center.position[0];
    document.getElementById('c_lat').value = sc.command_center.position[1];
  }
  state.fusion = sc.fusion_algorithm || (FUSION[0]||"");
  document.getElementById('fusion_algo').value = state.fusion;
  state.sensors = (sc.sensors||[]).map(s=>{
    const lib = LIB[s.sensor_model];
    return { _id: ++sid, model: s.sensor_model || 'radar_near',
      name: s.name||'', position: s.position, algorithm: s.algorithm||'',
      _ground: s.mount === 'ground',
      boresight_az_deg: s.boresight_az_deg||0, boresight_el_deg: s.boresight_el_deg||0,
      kind: s.kind };
  });
  state.targets = (sc.targets||[]).map(t=>{
    const p = PRESET[t.name] || PRESET["无人机"];
    return { _id: ++tid, _type: t.name||'无人机', id: t.id, name: t.name, model: t.model,
      class_cn: t.class_cn, team: t.team, rcs_m2: t.rcs_m2, rcs_sigma: t.rcs_sigma,
      speed_mps: t.speed_mps, max_accel: t.max_accel, start_offset_s: t.start_offset_s,
      emitter: t.emitter, acoustic: t.acoustic, optical: t.optical, threat: t.threat,
      _wpText: (t.waypoints||[]).map(w=>w.join(', ')).join('\n'),
      _count: 1, _spacing_m: 60 };
  });
  render();
}

/* ============================ 启动 ============================ */
(async function init(){
  initWorkspace();
  // 先确认登录状态：没登录直接回登录页（防直接输网址绕过）
  try{
    const rm = await fetch('/api/me'); const jm = await rm.json();
    if(!jm.ok){ location.href = '/login'; return; }
    ME = jm.user;
    applyRole(ME);
  }catch(e){ location.href = '/login'; return; }

  await reloadLib();
  state.fusion = FUSION[0] || "";
  document.getElementById('fusion_algo').innerHTML =
    FUSION.map(a=>'<option>'+a+'</option>').join('');
  document.getElementById('fusion_algo').value = state.fusion;
  initLibSelect();
  await initMap();
  setTimeout(()=>{ if(map) map.invalidateSize(); }, 200);
  // 默认布一套：中心近程雷达 + 被动 3 站组网 + 光电（偏东）+ 声学（偏南），错开避免图标标签叠成一团
  const _lon = +document.getElementById('s_lon').value, _lat = +document.getElementById('s_lat').value;
  const _alt = centerAlt();
  addSensor('radar_near');
  addEsmNet();
  addSensor('eo_tracker',      {position:[_lon+0.028, _lat+0.012, _alt], _ground:true, name:"光电跟踪仪-1"});
  addSensor('acoustic_array',  {position:[_lon-0.026, _lat-0.026, _alt], _ground:true, name:"声学阵列-1"});
  addTarget('无人机'); addTarget('巡飞弹');
  refreshScenList();
  render();
  const m = location.search.match(/[?&]tab=([0-5])/);
  if(m) showTab(+m[1]);


})();
