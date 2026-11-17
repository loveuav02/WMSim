const worldNames = ['physical', 'perception', 'decision'];
let decisionMode = 'situation';
function notifyDecisionFrame(message){
  const frame=document.getElementById('decision_situation_frame');
  if(frame?.hasAttribute('src')) frame.contentWindow?.postMessage(message,location.origin);
}
function showDecisionMode(mode){
  if(!['situation','evaluation'].includes(mode)) mode='situation';
  decisionMode=mode;
  for(const name of ['situation','evaluation']){
    const selected=name===mode;
    document.getElementById('decision-'+name).hidden=!selected;
    document.getElementById('decision-'+name+'-tab').setAttribute('aria-selected',String(selected));
  }
  const frame=document.getElementById(mode==='situation'?'decision_situation_frame':'decision_evaluation_frame');
  if(!frame.hasAttribute('src')) frame.src=frame.dataset.src;
  if(mode==='situation') frame.contentWindow?.postMessage({type:'world-visible'},location.origin);
}
function showWorld(name, updateUrl = true) {
  if (!worldNames.includes(name)) name = 'physical';
  for (const world of worldNames) {
    const selected = world === name;
    const tab = document.getElementById('tab-' + world);
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
    const panel = document.getElementById('world-' + world);
    panel.hidden = !selected;
    if (selected && world==='decision') showDecisionMode(decisionMode);
    else if (selected) panel.querySelectorAll('iframe[data-src]').forEach(frame => {
      if (!frame.hasAttribute('src')) frame.src = frame.dataset.src;
      frame.contentWindow?.postMessage({type: 'world-visible'}, location.origin);
    });
  }
  if (updateUrl) history.replaceState(null, '', '/portal#' + name);
}
document.querySelectorAll('[data-world]').forEach((tab, index) => {
  tab.addEventListener('click', () => showWorld(tab.dataset.world));
  tab.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? 2 : (index + (event.key === 'ArrowRight' ? 1 : 2)) % 3;
    showWorld(worldNames[next]); document.getElementById('tab-' + worldNames[next]).focus();
  });
});
window.addEventListener('hashchange', () => showWorld(location.hash.slice(1), false));
window.addEventListener('message', event => {
  if (event.origin !== location.origin) return;
  if (event.data?.type === 'open-world') showWorld(event.data.world);
  if (event.data?.type === 'scenario-changed') {
    notifyDecisionFrame({type:'scenario-changed',sceneName:event.data.sceneName});
  }
  if (event.data?.type === 'generation-complete') {
    notifyDecisionFrame({type:'generation-complete',sceneName:event.data.sceneName});
    const evaluation=document.getElementById('decision_evaluation_frame');
    if(evaluation?.hasAttribute('src')) evaluation.src=evaluation.dataset.src+'?t='+Date.now();
  }
});
(async () => {
  try {
    const response = await fetch('/api/me', {cache: 'no-store'});
    const data = await response.json();
    if (!data.user) { location.replace('/login?next=/portal'); return; }
    document.getElementById('uname').textContent = data.user.display_name || data.user.username;
    const state = document.getElementById('service_state'); state.textContent = '服务已连接'; state.classList.add('ok');
    showWorld(location.hash.slice(1) || new URLSearchParams(location.search).get('world') || 'physical');
  } catch (_) { document.getElementById('service_state').textContent = '服务连接失败，请刷新页面'; }
})();
