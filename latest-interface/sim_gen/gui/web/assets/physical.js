const stage = document.getElementById('stage');
const viewport = document.getElementById('scene_viewport');
const image = document.getElementById('scene_image');
const backdrop = stage.querySelector('.scene-backdrop');
const sceneName = document.getElementById('scene_name');
const sceneSelect = document.getElementById('scene_select');

const SCENE_KEY = 'simgen.physicalScene';
const scenes = {
  tiananmen: {
    name: '北京 · 天安门 10 km × 10 km',
    image: '/web/physical/beijing-tiananmen-10km.jpg?v=20261113-loaded-square',
    alt: '北京天安门周边 10 km × 10 km UE 场景全景俯视图'
  },
  beihang: {
    name: '北京 · 北航海淀校区 5 km × 5 km',
    image: '/web/physical/beihang-campus-5km.jpg?v=20261117-white-model',
    alt: '北京航空航天大学海淀校区周边 5 km × 5 km UE 白模场景全景俯视图'
  }
};

let scale = 1;
let panX = 0;
let panY = 0;
let dragging = false;
let dragStartX = 0;
let dragStartY = 0;
let dragOriginX = 0;
let dragOriginY = 0;

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function clampPan() {
  const maxX = viewport.clientWidth * (scale - 1) / 2;
  const maxY = viewport.clientHeight * (scale - 1) / 2;
  panX = clamp(panX, -maxX, maxX);
  panY = clamp(panY, -maxY, maxY);
}

function applyTransform() {
  clampPan();
  image.style.transform = `translate3d(${panX}px, ${panY}px, 0) scale(${scale})`;
  viewport.classList.toggle('is-pannable', scale > 1.001);
}

function resetTransform() {
  scale = 1;
  panX = 0;
  panY = 0;
  applyTransform();
}

function setZoom(nextScale) {
  const oldScale = scale;
  scale = clamp(nextScale, 1, 6);
  if (scale === 1) {
    panX = 0;
    panY = 0;
  } else if (oldScale > 0) {
    const ratio = scale / oldScale;
    panX *= ratio;
    panY *= ratio;
  }
  applyTransform();
}

function showScene(id, persist = true) {
  if (!scenes[id]) id = 'tiananmen';
  const scene = scenes[id];
  resetTransform();
  image.classList.add('is-switching');
  const reveal = () => image.classList.remove('is-switching');
  image.addEventListener('load', reveal, { once: true });
  image.src = scene.image;
  if (image.complete) requestAnimationFrame(reveal);
  image.alt = scene.alt;
  backdrop.style.backgroundImage = `url("${scene.image}")`;
  sceneName.textContent = scene.name;
  sceneSelect.value = id;
  stage.setAttribute('aria-label', scene.alt);
  document.title = `物理世界 · ${scene.name}`;
  if (persist) localStorage.setItem(SCENE_KEY, id);
}

sceneSelect.addEventListener('change', () => showScene(sceneSelect.value));

viewport.addEventListener('wheel', event => {
  event.preventDefault();
  setZoom(scale * (event.deltaY < 0 ? 1.16 : 0.86));
}, { passive: false });

viewport.addEventListener('pointerdown', event => {
  if (scale <= 1.001 || event.button !== 0) return;
  dragging = true;
  dragStartX = event.clientX;
  dragStartY = event.clientY;
  dragOriginX = panX;
  dragOriginY = panY;
  viewport.classList.add('is-dragging');
  viewport.setPointerCapture(event.pointerId);
});

viewport.addEventListener('pointermove', event => {
  if (!dragging) return;
  panX = dragOriginX + event.clientX - dragStartX;
  panY = dragOriginY + event.clientY - dragStartY;
  applyTransform();
});

function finishDrag(event) {
  if (!dragging) return;
  dragging = false;
  viewport.classList.remove('is-dragging');
  if (viewport.hasPointerCapture(event.pointerId)) viewport.releasePointerCapture(event.pointerId);
}

viewport.addEventListener('pointerup', finishDrag);
viewport.addEventListener('pointercancel', finishDrag);
viewport.addEventListener('dblclick', resetTransform);
window.addEventListener('resize', applyTransform);

document.getElementById('zoom_out').addEventListener('click', () => setZoom(scale / 1.25));
document.getElementById('zoom_in').addEventListener('click', () => setZoom(scale * 1.25));
document.getElementById('zoom_reset').addEventListener('click', resetTransform);

window.addEventListener('storage', event => {
  if (event.key === SCENE_KEY && event.newValue) showScene(event.newValue, false);
});

const requestedScene = new URLSearchParams(location.search).get('scene');
showScene(requestedScene || localStorage.getItem(SCENE_KEY) || 'tiananmen', Boolean(requestedScene));

document.getElementById('fullscreen').addEventListener('click', () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else stage.requestFullscreen?.();
});
