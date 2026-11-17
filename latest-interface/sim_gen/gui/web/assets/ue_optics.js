const cards = new Map();
let lastLogAt = 0;

const fmt = (v, digits=1) => Number.isFinite(Number(v)) ? Number(v).toFixed(digits) : '--';
const text = (id, value) => { const el=document.getElementById(id); if(el) el.textContent=value; };
function actualVerticalFov(sensor){
  const w=Number(sensor.resolution?.[0]), h=Number(sensor.resolution?.[1]);
  const hfov=Number(sensor.hfov_deg);
  if(!(w>0&&h>0&&hfov>0)) return NaN;
  return 2*Math.atan(Math.tan(hfov*Math.PI/360)*h/w)*180/Math.PI;
}

function metric(label, value){
  const box=document.createElement('div'); box.className='metric';
  const l=document.createElement('span'); l.textContent=label;
  const v=document.createElement('b'); v.textContent=value;
  box.append(l,v); return box;
}

function makeCard(sensor){
  const card=document.createElement('article'); card.className='sensor-card'; card.dataset.token=sensor.token;
  const head=document.createElement('div'); head.className='sensor-head';
  const title=document.createElement('h2'); title.textContent=sensor.name||('光学传感器 '+sensor.id);
  const sub=document.createElement('small'); sub.textContent='ID '+sensor.id+' · '+(sensor.camera||''); title.appendChild(sub);
  const ready=document.createElement('span'); ready.className='ready'; ready.textContent='等待首帧'; head.append(title,ready);

  const views=document.createElement('div'); views.className='views';
  const images={};
  [['visible','可见光'],['infrared','红外']].forEach(([key,label])=>{
    const view=document.createElement('div'); view.className='view';
    const waiting=document.createElement('span'); waiting.className='waiting'; waiting.textContent='等待 '+label+' 图像';
    const img=document.createElement('img'); img.alt=(sensor.name||'光学传感器')+' '+label;
    img.addEventListener('error',()=>img.removeAttribute('src'));
    const channel=document.createElement('span'); channel.className='channel'; channel.textContent=label;
    view.append(waiting,img,channel); views.appendChild(view); images[key]=img;
  });
  const meta=document.createElement('div'); meta.className='sensor-meta';
  card.append(head,views,meta);
  document.getElementById('sensor_grid').appendChild(card);
  const row={card,ready,meta,images,lastFrame:''}; cards.set(sensor.token,row); return row;
}

function updateCard(sensor){
  const row=cards.get(sensor.token)||makeCard(sensor);
  row.ready.textContent=sensor.ready ? '实时画面' : '等待首帧';
  row.ready.classList.toggle('on',!!sensor.ready);
  row.meta.replaceChildren(
    metric('经纬高',`${fmt(sensor.position?.[0],5)}, ${fmt(sensor.position?.[1],5)}, ${fmt(sensor.position?.[2],0)} m`),
    metric('分辨率',`${sensor.resolution?.[0]||'--'} × ${sensor.resolution?.[1]||'--'}`),
    metric('传感器视场（GUI同步）',`${fmt(sensor.hfov_deg)}° × ${fmt(actualVerticalFov(sensor))}°`),
    metric('更新 / 量程',`${fmt(sensor.update_hz)} Hz / ${fmt(sensor.range_km)} km`),
    metric('初始方位 / 俯仰',`${fmt(sensor.boresight_az_deg)}° / ${fmt(sensor.boresight_el_deg)}°`)
  );
  const target=sensor.tracking_target;
  const tracking=document.createElement('div'); tracking.className='tracking';
  if(target){
    const title=document.createElement('strong'); title.textContent=`跟踪 UAV${target.id} · ${target.model||target.name||'四旋翼'}`;
    const detail=document.createElement('span');
    detail.textContent=`速度 ${fmt(target.speed_mps)} m/s　最大加速度 ${fmt(target.max_accel)} m/s²　`+
      `尺寸 ${(target.size_m||[]).map(v=>fmt(v,2)).join(' × ')} m　`+
      `航点 ${target.waypoint_count??'--'}　延迟 ${fmt(target.start_offset_s)} s　距离 ${fmt(target.range_m/1000,2)} km`;
    tracking.append(title,detail);
  }else{
    tracking.textContent='正在获取四旋翼位置并调整云台指向…';
  }
  row.meta.appendChild(tracking);
  if(sensor.ready && sensor.last_frame && sensor.last_frame!==row.lastFrame){
    row.lastFrame=sensor.last_frame;
    const stamp=encodeURIComponent(sensor.last_frame);
    row.images.visible.src=`${sensor.visible_url}?t=${stamp}`;
    row.images.infrared.src=`${sensor.infrared_url}?t=${stamp}`;
  }
}

function updateState(status){
  text('city',status.city||'北京'); text('project',status.projectname||'--');
  text('sensor_count',status.sensor_count??'--'); text('target_count',status.target_count??'--');
  const badge=document.getElementById('state_badge');
  const names={queued:'等待启动',starting:'正在启动',running:'实时运行',failed:'启动失败',stopped:'已停止',no_targets:'无四旋翼'};
  badge.textContent=names[status.state]||status.state||'未知'; badge.className='state '+(status.state||'starting');
  const notice=document.getElementById('notice');
  if(status.state==='running') notice.className='notice hidden';
  else{
    notice.className='notice'+(status.state==='failed'?' failed':'');
    const title=notice.querySelector('b'), desc=notice.querySelector('p');
    if(status.state==='failed'){
      title.textContent='UE 联合仿真启动失败'; desc.textContent=status.error||'请展开运行日志查看原因。';
      document.getElementById('log_panel').open=true;
    }else if(status.state==='no_targets'){
      title.textContent='当前想定没有四旋翼';
      desc.textContent='UE 不会生成其他类型目标，数据生成与算法评估仍可继续。';
      notice.querySelector('.spinner').style.display='none';
    }else if(status.state==='stopped'){
      title.textContent='UE 联合仿真已停止'; desc.textContent='返回想定编辑页可按当前参数重新启动。';
      notice.querySelector('.spinner').style.display='none';
    }else{
      title.textContent='正在启动 UE 北京场景'; desc.textContent='首轮加载 Cesium 地形和多路相机可能需要几分钟。';
    }
  }
  (status.sensors||[]).forEach(updateCard);
  document.getElementById('stop_btn').disabled=status.state==='stopped'||status.state==='failed'||status.state==='no_targets';
}

async function refreshLog(force=false){
  const now=Date.now(); if(!force && now-lastLogAt<3000) return; lastLogAt=now;
  try{ const r=await fetch('/api/ue/log',{cache:'no-store'}); if(r.ok) text('runtime_log',await r.text()||'暂无日志'); }catch(_){ }
}

async function poll(){
  try{
    const r=await fetch('/api/ue/status',{cache:'no-store'});
    if(r.status===401){ location.href='/login'; return; }
    const status=await r.json(); updateState(status); await refreshLog(status.state==='failed');
  }catch(err){
    const badge=document.getElementById('state_badge'); badge.textContent='连接中断'; badge.className='state failed';
  }
}

document.getElementById('stop_btn').addEventListener('click',async()=>{
  const btn=document.getElementById('stop_btn'); btn.disabled=true; btn.textContent='正在停止…';
  try{ await fetch('/api/ue/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}); }
  finally{ btn.textContent='停止 UE'; await poll(); }
});
document.getElementById('log_panel').addEventListener('toggle',e=>{if(e.target.open)refreshLog(true);});
poll(); setInterval(poll,400);
