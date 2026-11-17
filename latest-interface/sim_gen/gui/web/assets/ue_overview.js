let lastFrame='';
let lastLogAt=0;
let pendingZoomSteps=0;
let zoomTimer=0;

const byId=id=>document.getElementById(id);
const setText=(id,value)=>{const el=byId(id);if(el)el.textContent=value;};
const number=(value,digits=1)=>Number.isFinite(Number(value))?Number(value).toFixed(digits):'--';
const stateNames={queued:'等待启动',starting:'正在启动',running:'实时运行',failed:'启动失败',stopped:'已停止',no_targets:'无四旋翼'};

function renderTargets(targets){
  const list=byId('target_list');
  list.replaceChildren();
  if(!targets.length){
    const empty=document.createElement('div');empty.className='target-empty';empty.textContent='暂无目标位置';list.appendChild(empty);return;
  }
  targets.forEach(target=>{
    const row=document.createElement('article');row.className='target-row';
    const head=document.createElement('header');
    const title=document.createElement('strong');title.textContent=`UAV${target.id} · ${target.model||target.name||'四旋翼'}`;
    const speed=document.createElement('em');speed.textContent=`${number(target.speed_mps)} m/s`;head.append(title,speed);
    const pos=document.createElement('p');
    pos.textContent=`N ${number(target.north_m)} m  /  E ${number(target.east_m)} m  /  ALT ${number(target.altitude_m)} m`;
    row.append(head,pos);list.appendChild(row);
  });
}

function updateFrame(overview){
  const image=byId('overview_frame');
  const ready=!!overview?.ready;
  setText('camera_height',overview?.height_m?`${number(overview.height_m/1000,2)} km`:'--');
  setText('coverage',overview?.ground_width_m?`${number(overview.ground_width_m/1000,1)} × ${number(overview.ground_height_m/1000,1)} km`:'--');
  setText('camera_fov',overview?.hfov_deg?`${number(overview.hfov_deg,0)}° × ${number(overview.vfov_deg,0)}°`:'--');
  setText('resolution',overview?.width?`${overview.width} × ${overview.height}`:'--');
  const zoomSteps=Number(overview?.zoom_steps||0);
  const viewMode=zoomSteps?`手动缩放 · ${number(overview?.zoom_percent,0)}%`:'自适应取景';
  setText('camera_state',ready?`${viewMode} · 实时取帧`:(overview?.error?'取帧异常':'等待首帧'));
  const error=byId('camera_error');error.textContent=overview?.error||'';error.classList.toggle('on',!!overview?.error);
  renderTargets(overview?.targets||[]);
  if(ready&&overview.last_frame&&overview.last_frame!==lastFrame){
    lastFrame=overview.last_frame;
    image.src=`${overview.visible_url}?t=${encodeURIComponent(lastFrame)}`;
    setText('frame_time',`FRAME ${lastFrame}`);
  }
  image.classList.toggle('ready',ready);
  byId('empty_state').classList.toggle('hidden',ready);
  byId('live_badge').classList.toggle('on',ready);
}

function updateStatus(status){
  setText('project_name',status.projectname||'等待场景数据');
  setText('city',status.city||'北京');
  setText('target_count',status.target_count??'--');
  setText('runtime_state',stateNames[status.state]||status.state||'未知');
  const badge=byId('state_badge');badge.textContent=stateNames[status.state]||status.state||'未知';badge.className=`state ${status.state||'starting'}`;
  const empty=byId('empty_state');
  if(status.state==='failed'||status.state==='stopped'||status.state==='no_targets'){
    empty.querySelector('b').textContent=status.state==='failed'?'UE 场景启动失败':
      (status.state==='no_targets'?'当前想定没有四旋翼':'UE 场景已停止');
    empty.querySelector('small').textContent=status.state==='no_targets'
      ?'UE 不会生成其他类型目标；返回想定编辑页选择含四旋翼的想定'
      :(status.error||'返回想定编辑页可重新启动');
    empty.querySelector('.spinner').style.display='none';
  }else{
    empty.querySelector('b').textContent='等待 UE 顶视相机';
    empty.querySelector('small').textContent='地形加载后将自动显示全场景';
    empty.querySelector('.spinner').style.display='';
  }
  byId('stop_btn').disabled=status.state==='stopped'||status.state==='failed'||status.state==='no_targets';
  updateFrame(status.overview||{});
}

async function refreshLog(force=false){
  const now=Date.now();if(!force&&now-lastLogAt<3000)return;lastLogAt=now;
  try{const response=await fetch('/api/ue/log',{cache:'no-store'});if(response.ok)setText('runtime_log',await response.text()||'暂无日志');}catch(_){ }
}

async function poll(){
  try{
    const response=await fetch('/api/ue/status',{cache:'no-store'});
    if(response.status===401){location.href='/login';return;}
    const status=await response.json();updateStatus(status);await refreshLog(status.state==='failed');
  }catch(_){
    const badge=byId('state_badge');badge.textContent='连接中断';badge.className='state failed';
  }
}

byId('fullscreen_btn').addEventListener('click',()=>{
  const stage=byId('scene_stage');
  if(document.fullscreenElement)document.exitFullscreen();else stage.requestFullscreen();
});
byId('stop_btn').addEventListener('click',async()=>{
  const button=byId('stop_btn');button.disabled=true;button.textContent='正在停止…';
  try{await fetch('/api/ue/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});}
  finally{button.textContent='停止 UE';await poll();}
});
byId('log_panel').addEventListener('toggle',event=>{if(event.target.open)refreshLog(true);});
byId('overview_frame').addEventListener('error',()=>{
  lastFrame='';
  byId('overview_frame').classList.remove('ready');byId('empty_state').classList.remove('hidden');
});

byId('scene_stage').addEventListener('wheel',event=>{
  if(!byId('overview_frame').classList.contains('ready'))return;
  event.preventDefault();
  pendingZoomSteps+=event.deltaY<0?1:-1;
  pendingZoomSteps=Math.max(-6,Math.min(6,pendingZoomSteps));
  clearTimeout(zoomTimer);
  zoomTimer=setTimeout(async()=>{
    const steps=pendingZoomSteps;pendingZoomSteps=0;
    if(!steps)return;
    try{
      const response=await fetch('/api/ue/overview/zoom',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({steps})});
      if(response.status===401){location.href='/login';return;}
    }catch(_){ }
  },70);
},{passive:false});

poll();setInterval(poll,500);
