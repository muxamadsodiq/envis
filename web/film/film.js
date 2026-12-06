import chapters from './timeline.js';

const byId = id => document.getElementById(id);
const player = byId('sound');
const screen = byId('screen');
const seek = byId('seek');
const captions = byId('captions');
const length = chapters.at(-1).start + chapters.at(-1).duration;
const audioReady = fetch('assets/narration.mp3').then(response => {
  if (!response.ok) throw new Error('Narration unavailable');
  return response.blob();
}).then(blob => new Promise((resolve, reject) => {
  player.addEventListener('loadedmetadata', resolve, {once:true});
  player.addEventListener('error', reject, {once:true});
  player.src = URL.createObjectURL(blob);
}));
audioReady.catch(() => { byId('play').title = 'Narration unavailable. Reload to retry.'; });
let visible = null;
let started = false;
let seekRequest = 0;
const lesson = new Map();
const demoWidth = 1180;
const format = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
seek.max = String(length);
byId('duration').textContent = format(Math.round(length));
byId('start-overlay').querySelector('small').textContent = `${format(Math.round(length))} · English narration`;

function preload(scene) {
  const frame = scene?.querySelector('iframe');
  if (frame && !frame.getAttribute('src')) frame.src = scene.dataset.url;
}

function trigger(doc, target, value, type = 'change') {
  if (!target || target.value === value) return target;
  target.value = value;
  target.dispatchEvent(new doc.defaultView.Event(type, {bubbles:true}));
  return target;
}

function point(scene, target) {
  const pointer = scene.querySelector('.pointer');
  pointer.hidden = !target;
  if (!target) return;
  target.scrollIntoView({block:'nearest', inline:'nearest'});
  const rect = target.getBoundingClientRect();
  const scale = pointer.parentElement.clientWidth / demoWidth;
  pointer.style.left = `${Math.round((rect.left + rect.width * .58) * scale)}px`;
  pointer.style.top = `${Math.round((rect.top + rect.height * .54) * scale)}px`;
}

function forest(scene, doc, time, previous) {
  const select = doc.getElementById('later');
  if (!select?.options.length) return null;
  const slider = doc.getElementById('swipe');
  const inspect = doc.getElementById('focus-candidate');
  const phase = time < 2.8 ? 0 : time < 6.9 ? 1 : time < 10.2 ? 2 : 3;
  if (phase === previous) return phase;
  trigger(doc, select, phase === 1 ? '2022' : '2025');
  if (phase === 3 && !inspect?.hidden) {
    inspect.click();
    point(scene, inspect);
  } else {
    trigger(doc, slider, phase === 1 ? '67' : phase ? '46' : '50', 'input');
    point(scene, select);
    if (phase === 0) doc.getElementById('reset-map')?.click();
  }
  scene.querySelector('.action').textContent = ['Compare summers', 'Change the year to 2022', 'Compare 2018 with 2025', 'Inspect a flagged patch'][phase];
  return phase === 3 && inspect?.hidden ? null : phase;
}

function activity(scene, doc, time, previous) {
  const mapKey = doc.getElementById('map-key');
  if (!mapKey?.textContent.includes('seasonal crop')) return null;
  const phase = time < 4 ? 0 : 1;
  if (previous === phase) return phase;
  const target = phase ? mapKey : doc.getElementById('metrics');
  scene.querySelector('.action').textContent = phase ? 'Green · yellow · gray' : '35 Sentinel‑2 observation dates';
  point(scene, target);
  return phase;
}

function water(scene, doc, time, previous) {
  const picker = doc.getElementById('crop-picker');
  if (!picker) return null;
  const phase = time < 4.8 ? 0 : time < 10.8 ? 1 : 2;
  if (phase === previous) return phase;
  trigger(doc, picker, phase === 2 ? 'chickpea' : 'wheat');
  const waterLabel = [...doc.querySelectorAll('label.field')].find(label => label.textContent.startsWith('Net water limit'));
  const limit = waterLabel?.querySelector('input');
  if (!limit) return null;
  trigger(doc, limit, phase ? '200' : '350', 'input');
  point(scene, phase === 2 ? doc.getElementById('crop-picker') : limit);
  scene.dataset.step = phase;
  scene.querySelector('.action').textContent = ['Sirdaryo · wheat', '200 mm limit · wheat needs 242 mm', 'Chickpea needs 172 mm · meets both targets'][phase];
  return phase;
}

const demos = {'forest-demo':forest, 'activity-demo':activity, 'water-demo':water};

function frame(time) {
  const index = chapters.findLastIndex(chapter => chapter.start <= time);
  const chapter = chapters[Math.max(0,index)];
  const scene = byId(chapter.id);
  if (visible !== scene) {
    visible?.classList.remove('current');
    visible = scene;
    scene.classList.add('current');
    lesson.delete(scene);
    captions.textContent = chapter.text;
    preload(scene);
    if (started && chapters[index + 1]) preload(byId(chapters[index + 1].id));
  }
  if (demos[chapter.id]) {
    const iframe = scene.querySelector('iframe');
    try {
      const doc = iframe.contentDocument;
      if (doc) lesson.set(scene, demos[chapter.id](scene, doc, time - chapter.start, lesson.get(scene)));
    } catch {
      // Cross-origin deployment still plays the footage and the chapter narration.
    }
  }
  seek.value = String(time);
  byId('clock').textContent = format(time);
}

function fadeStarted() {
  started = true;
  byId('start-overlay').hidden = true;
  const next = chapters.find(chapter => demos[chapter.id]);
  if (next) preload(byId(next.id));
}

async function play() {
  fadeStarted();
  if (player.ended) player.currentTime = 0;
  try {
    await audioReady;
    await player.play();
  } catch {
    byId('play').title = 'Audio could not start. Reload this page and press Play.';
  }
}

byId('start').addEventListener('click', play);
byId('play').addEventListener('click', () => player.paused ? play() : player.pause());
seek.addEventListener('input', async () => {
  const time = Number(seek.value);
  const request = ++seekRequest;
  fadeStarted();
  frame(time);
  try {
    await audioReady;
    if (request === seekRequest) player.currentTime = time;
  } catch {
    // The visual chapters remain accessible if audio loading fails.
  }
});
for (const event of ['play','pause','ended']) player.addEventListener(event, () => {
  const button = byId('play');
  button.textContent = player.paused ? '▶' : 'Ⅱ';
  button.setAttribute('aria-label', player.paused ? 'Play' : 'Pause');
});
player.addEventListener('timeupdate', () => frame(player.currentTime));
byId('subtitle').addEventListener('click', event => {
  captions.hidden = !captions.hidden;
  event.currentTarget.setAttribute('aria-pressed', String(!captions.hidden));
});
byId('full').addEventListener('click', async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else if (screen.requestFullscreen) await screen.requestFullscreen();
});
const resizeDemo = new ResizeObserver(entries => {
  for (const {target} of entries) {
    if (!target.clientWidth) continue;
    const scale = target.clientWidth / demoWidth;
    const iframe = target.querySelector('iframe');
    iframe.style.width = `${demoWidth}px`;
    iframe.style.height = `${Math.ceil(target.clientHeight / scale)}px`;
    iframe.style.transform = `scale(${scale})`;
  }
});
for (const iframe of document.querySelectorAll('iframe')) {
  resizeDemo.observe(iframe.parentElement);
  iframe.addEventListener('load', () => frame(player.currentTime));
}
setInterval(() => {
  if (visible?.matches('.demo') && lesson.get(visible) == null && player.paused) frame(player.currentTime);
}, 300);
frame(0);
