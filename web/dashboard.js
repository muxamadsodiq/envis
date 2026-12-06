import { cropBudgetClass, cropBudgetClasses, estimateIrrigation, evaluateCropScreen, locateCropCell, sampleCropGrid } from './crop-screen.js';
import { candidateCauseLabel, candidateReferencePoint, modelCauseLabel } from './forest-candidates.mjs?v=envis-model-class-20261206';
import { activityAtPixel, coordinateLabel, landCoverLabel, readMapPixel } from './map-inspection.mjs';

const el = id => document.getElementById(id);
const empty = { type: 'FeatureCollection', features: [] };
const state = { view: 'forest', period: 'annual', crop: 'apple', cropLayer: 'rainfed', cultivar: null,
  cropBudget: {}, compareCrops: false, region: 'UZ-TO', factors: {}, site: null, outlookArea: 'UZ', outlookMonth: null,
  acquisitionDate: null, pendingForestLayer: null };
const countryExtent = [[55.95, 37.17], [73.17, 45.61]];
const pilotPath = 'data/forest/pilot/';
const districtPath = 'data/forest/district/';
const contextPath = 'data/forest/context/';
const casePath = contextPath + 'cause-cases/';
const causeIndexPaths = {
  [districtPath]: contextPath + 'district-cause-estimates.json',
  [pilotPath]: contextPath + 'pilot-cause-estimates.json'
};
const waterAuditPath = contextPath + 'water-crosscheck.json';
const protectedSummaryPath = contextPath + 'protected-area-annual.json';
const firmsPath = contextPath + 'firms-fire/';
const landsatPath = contextPath + 'landsat-review/';
const activityPath = 'data/crop-activity/manifest.json';
const landClassesPath = contextPath + 'land-classes.json';
const display = new Intl.NumberFormat('en', { maximumFractionDigits: 1 });
const plural = (n, singular) => `${n} ${singular}${n === 1 ? '' : 's'}`;
const real = x => typeof x === 'number' && Number.isFinite(x);
const show = (x, decimals) => real(x) ? x.toFixed(decimals) : '—';
const percent = x => real(x) ? `${(x * 100).toFixed(1)}%` : '—';
const en = value => typeof value === 'string' ? value : value?.en || '';
const same = (a, b) => String(a) === String(b);
const statuses = { suitable: '#21864a', conditional: '#d5a62b', unsuitable: '#b84a3c', unknown: '#a5a8a0' };
const headings = {
  vegetation: ['Vegetation through time', 'Compare cloud-screened NDVI across Uzbekistan. Higher NDVI generally indicates more active green vegetation.'],
  forest: ['Forest loss', 'Compare summer Sentinel‑2 observations. Select a marked area to see the year, area, and evidence.'],
  crops: ['Crop screening', 'Choose a crop and map layer. Select an area to see local map values and screen a planting site.'],
  outlook: ['NDVI outlook', 'Explore estimated vegetation activity by region and see how the model performed on past months.'],
  radar: ['Radar observations', 'Compare Sentinel‑1 VV backscatter from the same pass direction and relative orbit.']
};
const mapStyle = {
  version: 8,
  sources: { osm: { type: 'raster', tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], tileSize: 256,
    maxzoom: 19, attribution: '© OpenStreetMap contributors' } },
  layers: [{ id: 'land', type: 'background', paint: { 'background-color': '#e6e9de' } },
    { id: 'streets', type: 'raster', source: 'osm', paint: { 'raster-opacity': 0.74, 'raster-saturation': -0.48 } }]
};
let maps, data, areaBounds, sequence, selectedExport, visibleCandidate;
let visibleCandidates = [];
let inspectionRequest = 0;

async function optional(path, options) {
  try {
    const response = await fetch(path, options);
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

const revalidate = { cache: 'no-cache' };
const studyAsset = (base, path, manifest) => manifest.generated_at ?
  `${base}${path}?release=${encodeURIComponent(manifest.generated_at)}` : base + path;

async function forestData() {
  const entries = await Promise.all([districtPath, pilotPath].map(async base => {
    const manifest = await optional(`${base}manifest.json`, revalidate);
    if (manifest?.years?.length >= 2) return { base, manifest, loss: null, loading: false };
    return null;
  }));
  return entries.filter(Boolean);
}

async function loadCandidates(study) {
  if (!study || study.loss || study.loading) return;
  study.loading = true;
  let current = study.manifest;
  for (let attempt=0; attempt<2; attempt++) {
    const report = current.hansen_report;
    const [result, agreement, estimates] = await Promise.all([optional(studyAsset(study.base, 'loss.geojson', current)),
      report ? optional(studyAsset(study.base, report, current)) : null,
      optional(causeIndexPaths[study.base], revalidate)]);
    const served = current.generated_at ? await optional(`${study.base}manifest.json`, revalidate) : current;
    if (served?.generated_at !== current.generated_at) {
      if (!served?.years?.length) break;
      current = served;
      continue;
    }
    if (Array.isArray(result?.features)) {
      study.manifest = current;
      study.loss = result;
      study.hansen = agreement;
      const expectedStudy = study.base === districtPath ? 'district' : 'pilot';
      study.causeEstimates = estimates?.study === expectedStudy &&
        estimates.districtGeneration === (current.generated_at ?? null) &&
        result.features.every(feature => Object.hasOwn(estimates.cases ?? {}, feature.properties.id)) ? estimates : null;
      const burn = data.burnDistrictIndex;
      if (study.base === districtPath && burn?.districtGeneration === current.generated_at) {
        const evidence = await optional(burn.summary);
        if (evidence?.districtGeneration === current.generated_at) study.burnEvidence = { ...evidence, url: burn.summary };
      }
      if (study.base === districtPath) {
        const [water, protectedSummary, firms, landsat] = await Promise.all([
          optional(waterAuditPath, revalidate), optional(protectedSummaryPath, revalidate),
          optional(firmsPath + 'latest.json', revalidate), optional(landsatPath + 'latest.json', revalidate)
        ]);
        study.waterAudit = water?.generated_from === current.generated_at ? water : null;
        study.protectedSummary = protectedSummary?.districtGeneration === current.generated_at ? protectedSummary : null;
        study.firms = firms?.districtGeneration === current.generated_at ? firms : null;
        study.landsat = landsat?.districtGeneration === current.generated_at ? landsat : null;
      }
    }
    break;
  }
  study.loading = false;
  if (state.view === 'forest' && data.forest === study) {
    optionSet(el('forest-area'), data.forestOptions.map(item => [item.base, forestScope(item.manifest)]), study.base);
    updateForestLayers(state.pendingForestLayer);
    if (el('forest-layer').value === state.pendingForestLayer) state.pendingForestLayer = null;
    dateSelect(true);
    adjustYears();
    render();
    openRequestedCandidate();
  }
}

const isPartial = manifest => manifest.status === 'partial' || manifest.mode === 'district_partial';
const forestScope = manifest => manifest.mode === 'pilot' ? 'Chimgan–Chorvoq pilot' :
  isPartial(manifest) ? 'Bo‘stonliq · partial district coverage' : 'Bo‘stonliq district';

function ownLayers(map) {
  map.addSource('regions', { type: 'geojson', data: empty });
  map.addLayer({ id: 'region-fill', type: 'fill', source: 'regions', paint: {
    'fill-opacity': 0.34, 'fill-color': ['coalesce', ['get', 'fill'], '#a5a8a0']
  } });
  map.addLayer({ id: 'region-line', type: 'line', source: 'regions', paint: {
    'line-color': '#687d6b', 'line-width': 0.75, 'line-opacity': 0.8
  } });
  map.addSource('area', { type: 'geojson', data: empty });
  map.addLayer({ id: 'area-line', type: 'line', source: 'area', paint: {
    'line-color': '#205b43', 'line-width': 2, 'line-opacity': 0.88
  } });
  map.addSource('protected', { type: 'geojson', data: empty });
  map.addLayer({ id: 'protected-line', type: 'line', source: 'protected', paint: {
    'line-color': '#2aab87', 'line-width': 2, 'line-dasharray': [2, 1]
  } });
  map.addSource('roads', { type: 'geojson', data: empty });
  map.addLayer({ id: 'roads-line', type: 'line', source: 'roads', paint: {
    'line-color': '#eab052', 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 0.6, 13, 1.8]
  } });
  map.addSource('site', { type: 'geojson', data: empty });
  map.addLayer({ id: 'site-dot', type: 'circle', source: 'site', paint: {
    'circle-radius': 9, 'circle-stroke-color': '#fff', 'circle-stroke-width': 3, 'circle-color': ['get', 'color']
  } });
}

function addLossLayers(map) {
  const color = ['case', ['==', ['get', 'baselineWaterScreen'], true], '#42839b', '#d52216'];
  map.addSource('patches', { type: 'geojson', data: empty });
  map.addLayer({ id: 'patch-fill', type: 'fill', source: 'patches', paint: {
    'fill-color': color, 'fill-opacity': 0.54
  } });
  map.addLayer({ id: 'patch-glow', type: 'line', source: 'patches',
    layout: { 'line-join': 'round' },
    paint: {
      'line-color': color, 'line-opacity': 0.66,
      'line-width': ['interpolate', ['linear'], ['zoom'], 8, 2.5, 12, 4, 16, 7],
      'line-blur': ['interpolate', ['linear'], ['zoom'], 8, 1.5, 12, 2.5, 16, 4]
    } });
}

function setGeo(map, id, geom) {
  const layer = geom?.type === 'FeatureCollection' || geom?.type === 'Feature' ? geom :
    geom ? { type: 'Feature', geometry: geom, properties: {} } : empty;
  map.getSource(id).setData(layer);
}

const activeFrames = new WeakMap();
function setImages(map, images) {
  const frames = activeFrames.get(map) || [];
  for (let i = 0; i < Math.max(frames.length, images.length); i++) {
    const id = `observation-${i}`;
    const source = map.getSource(id);
    const frame = images[i];
    if (!frame) {
      if (frames[i]?.visible) {
        map.setLayoutProperty(id, 'visibility', 'none');
        frames[i].visible = false;
      }
    } else if (source) {
      if (frames[i].url !== frame.url || String(frames[i].corners) !== String(frame.corners)) {
        source.updateImage({ url: frame.url, coordinates: frame.corners });
      }
      if (!frames[i].visible) map.setLayoutProperty(id, 'visibility', 'visible');
      frames[i] = { ...frame, visible: true };
    } else {
      map.addSource(id, { type: 'image', url: frame.url, coordinates: frame.corners });
      map.addLayer({ id, source: id, type: 'raster', paint: {
        'raster-opacity': 0.93, 'raster-fade-duration': 0
      } }, 'area-line');
      frames[i] = { ...frame, visible: true };
    }
  }
  activeFrames.set(map, frames);
}

const corners = (w, s, e, n) => [[w,n], [e,n], [e,s], [w,s]];
function extentFrom(tiles) {
  const box = new maplibregl.LngLatBounds();
  for (const { bounds: [w,s,e,n] } of tiles) box.extend([w,s]).extend([e,n]);
  return box;
}

function renderMetrics(items) {
  el('metrics').replaceChildren(...items.map(([label, value, tone]) => {
    const group = document.createElement('div');
    group.className = 'metric';
    if (tone) group.dataset.tone = tone;
    const title = document.createElement('small');
    const metric = document.createElement('strong');
    title.textContent = label;
    metric.textContent = value;
    group.append(title, metric);
    return group;
  }));
}

function method(text, sources = []) {
  const p = document.createElement('p');
  p.textContent = text;
  const nodes = [p];
  if (sources.length) {
    const list = document.createElement('ul');
    for (const [label, url] of sources) {
      if (!url) continue;
      const row = document.createElement('li');
      const link = document.createElement('a');
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = label;
      row.append(link);
      list.append(row);
    }
    nodes.push(list);
  }
  el('method-body').replaceChildren(...nodes);
}

function forestValidationTable(transfer, title) {
  if (!transfer?.n) return;
  const table = document.createElement('table');
  table.className = 'crop-table validation-table';
  table.createCaption().textContent = title;
  const headers = table.createTHead().insertRow();
  for (const label of ['Model', 'Precision', 'Recall', 'F1']) {
    const cell = document.createElement('th');
    cell.scope = 'col';
    cell.textContent = label;
    headers.appendChild(cell);
  }
  const body = table.createTBody();
  for (const [label, scores] of [['Issued', transfer.published], ['Retrained', transfer.retrained]]) {
    const row = body.insertRow();
    for (const value of [label, percent(scores.precision), percent(scores.recall), percent(scores.f1)]) {
      row.insertCell().textContent = value;
    }
  }
  el('method-body').append(table);
}

function protectedAreaTable(report, before, after) {
  if (!report?.rows?.length) return;
  const relevant = report.rows.filter(row => row.year > before && row.year <= after);
  const totals = new Map();
  for (const { zoneId, zone, areaHa } of relevant) {
    const row = totals.get(zoneId) || { zone, area: 0 };
    row.area += areaHa;
    totals.set(zoneId, row);
  }
  const table = document.createElement('table');
  table.className = 'crop-table validation-table';
  table.createCaption().textContent = 'Candidate area by mapped protected boundary';
  const header = table.createTHead().insertRow();
  for (const label of ['Area', 'Hectares']) {
    const cell = document.createElement('th');
    cell.scope = 'col';
    cell.textContent = label;
    header.append(cell);
  }
  const body = table.createTBody();
  for (const { zone, area } of totals.values()) {
    const row = body.insertRow();
    row.insertCell().textContent = zone;
    row.insertCell().textContent = show(area, 2);
  }
  const note = document.createElement('p');
  note.textContent = report.method;
  el('method-body').append(table, note);
}

function exportLinks(links) {
  el('exports').replaceChildren(...links.map(([label, url]) => {
    const link = document.createElement('a');
    link.href = url;
    link.download = '';
    link.textContent = label;
    return link;
  }));
  el('exports').hidden = !links.length;
}

function trend(label, points, scale, forecastFrom = null) {
  const canvas = el('trend-chart');
  el('trend').hidden = points.length < 2;
  if (points.length < 2) return;
  el('trend-label').textContent = label;
  canvas.setAttribute('aria-label', points.map(([date,value], index) =>
    real(value) ? `${forecastFrom !== null && index >= forecastFrom ? 'Forecast ' : ''}${date}: ${value.toFixed(3)}` : null
  ).filter(Boolean).join('; '));
  const context = canvas.getContext('2d');
  const [width,height] = [canvas.width, canvas.height];
  context.clearRect(0,0,width,height);
  context.strokeStyle = '#d3d9ca';
  for (const y of [10,28,46]) {
    context.beginPath(); context.moveTo(4,y); context.lineTo(width - 4,y); context.stroke();
  }
  context.strokeStyle = '#237650';
  context.fillStyle = '#237650';
  context.lineWidth = 2;
  const indexToX = index => 6 + index * (width - 12) / (points.length - 1);
  const yFor = value => 8 + (scale[1] - value) * 39 / Math.max(scale[1] - scale[0], 0.001);
  const plot = (start, end) => {
    context.beginPath();
    let connected = false;
    for (let index = start; index < end; index++) {
      const value = points[index][1];
      if (!real(value)) { connected = false; continue; }
      const [x,y] = [indexToX(index), yFor(value)];
      if (connected) context.lineTo(x,y); else context.moveTo(x,y);
      connected = true;
    }
    context.stroke();
  };
  context.setLineDash([]);
  plot(0, forecastFrom ?? points.length);
  if (forecastFrom !== null) {
    context.setLineDash([4, 3]);
    context.strokeStyle = '#946428';
    plot(Math.max(0, forecastFrom - 1), points.length);
    context.setLineDash([]);
  }
  context.font = '11px system-ui';
  context.fillStyle = '#53635a';
  context.fillText(points[0][0],6,62);
  const last = String(points.at(-1)[0]);
  context.fillText(last,width - 6 - context.measureText(last).width,62);
}

function detail(text) {
  const container = el('details');
  container.classList.remove('candidate-details', 'site-details');
  container.replaceChildren();
  container.textContent = text;
  container.hidden = !text;
}

function inspectionDetails(titleText, rows, style) {
  const container = el('details');
  container.classList.remove('candidate-details', 'site-details');
  container.classList.add(style);
  const title = document.createElement('strong');
  title.className = 'candidate-detail-title';
  title.textContent = titleText;
  const list = document.createElement('dl');
  list.className = 'candidate-detail-list';
  for (const [label, value] of rows) {
    const term = document.createElement('dt');
    term.textContent = label;
    const description = document.createElement('dd');
    description.textContent = String(value);
    list.append(term, description);
  }
  container.replaceChildren(title, list);
  container.hidden = false;
  container.scrollIntoView({block:'nearest'});
}

function optionSet(select, entries, value) {
  select.replaceChildren(...entries.map(([key, label]) => new Option(label, key)));
  if (entries.some(([key]) => same(key, value))) select.value = value;
  select.disabled = !entries.length;
}

function framesFor() {
  if (state.view === 'forest') return data.forest?.manifest.years.map(year => ({ id: year, label: year })) || [];
  if (state.view === 'radar') return data.radar?.frames.map(frame => ({ ...frame, id: frame.year, label: frame.year })) || [];
  if (state.view !== 'vegetation') return [];
  const records = state.period === 'eight' ? data.eight?.periods || [] : data.vegetation?.[state.period] || [];
  return records.filter(record => record.overlay || record.image).map(record => ({
    ...record, id: record.id || record.month || record.year, label: record.id || record.month || record.year
  }));
}

function dateSelect(remember = false) {
  sequence = framesFor();
  const choices = sequence.map(({ id, label }) => {
    const coverage = state.view === 'forest' && data.forest?.manifest.usable_pct_by_year?.[id];
    return [id, real(coverage) ? `${label} · ${show(coverage, 1)}% clear` : label];
  });
  const values = remember ? [el('earlier').value, el('later').value] : [sequence[0]?.id, sequence.at(-1)?.id];
  optionSet(el('earlier'), choices, values[0]);
  optionSet(el('later'), choices, values[1]);
  if (sequence.length < 2) {
    el('earlier').disabled = true;
    el('later').disabled = true;
  }
  el('forest-display').hidden = state.view !== 'forest';
  el('frequency-field').hidden = state.view !== 'vegetation';
  el('comparison-controls').hidden = state.view === 'crops' || !sequence.length;
}

function adjustYears() {
  const earlier = el('earlier');
  const later = el('later');
  if (later.selectedIndex <= earlier.selectedIndex && sequence.length > 1) {
    if (earlier.selectedIndex === sequence.length - 1) earlier.selectedIndex -= 1;
    later.selectedIndex = earlier.selectedIndex + 1;
  }
  for (const [index, option] of [...earlier.options].entries()) option.disabled = index >= later.selectedIndex;
  for (const [index, option] of [...later.options].entries()) option.disabled = index <= earlier.selectedIndex;
}

function drawLegend(mode) {
  const gradient = (palette, fallback) => {
    if (!palette?.length) return fallback;
    const minimum = palette[0].value, maximum = palette.at(-1).value;
    return `linear-gradient(90deg,${palette.map(({value,color}) => `${color} ${(value-minimum)/(maximum-minimum)*100}%`).join(',')})`;
  };
  const ndvi = gradient(data.vegetation?.palette, 'linear-gradient(90deg,#bea48c,#cbd865,#165438)');
  const keys = {
    vegetation: `<div><b>NDVI</b></div><div class="legend-bar" style="background:${ndvi}"></div><div class="legend-scale"><span>−0.2</span><span>0.0</span><span>0.3</span><span>1.0</span></div>`,
    forest: '<div><span class="candidate-key is-loss"></span> Potential loss on the later image · click an area</div>',
    radar: '<div><b>VV backscatter</b></div><div class="legend-bar" style="background:linear-gradient(90deg,#202020,#eee)"></div><div class="legend-scale"><span>−26 dB</span><span>+3 dB</span></div>',
    crops: '<div>Gray · No verified site assessment</div>',
    outlook: ''
  };
  el('map-key').innerHTML = keys[mode];
}

function cropCatalog() {
  const entries = new Map((data.crops?.crops || []).map(crop => [crop.id, en(crop.name)]));
  for (const [id, name] of Object.entries(data.cropZones?.cropNames || {})) entries.set(id, name);
  return entries;
}

function cropControls() {
  const panel = el('crop-controls');
  panel.replaceChildren();
  if (!data.crops) return;
  const makeField = (label, id, options, value) => {
    const field = document.createElement('label');
    field.className = 'field';
    field.textContent = label;
    const select = document.createElement('select');
    select.id = id;
    optionSet(select, options, value);
    field.append(select);
    return [field, select];
  };
  const entries = data.boundaries.features.map(feature => [feature.properties.code, feature.properties.shapeName]);
  const [cropField, picker] = makeField('Crop', 'crop-picker', [...cropCatalog()], state.crop);
  const [regionField, region] = makeField('Region', 'region-picker', entries, state.region);
  picker.addEventListener('change', () => {
    const previousUnit = cropMapLayers(state.crop).yieldIrrigated?.units;
    state.crop = picker.value;
    if (cropMapLayers(state.crop).yieldIrrigated?.units !== previousUnit) state.cropBudget.output = null;
    state.factors = {};
    cropControls();
    render();
  });
  region.addEventListener('change', () => selectRegion(region.value));
  const grid = document.createElement('div');
  grid.className = 'grid-two';
  grid.append(cropField, regionField);
  const layers = cropMapLayers(state.crop);
  const choices = Object.entries(layers).map(([id, layer]) => [id, layer.label]);
  if (data.cropActivity?.overlay) choices.unshift(['activity', data.cropActivity.label]);
  if (matchingBudgetGrid(layers)) choices.push(['budget', 'Water budget and output targets']);
  const records = cultivarRecords();
  if (records.length) choices.push(['orchard', 'Cultivar regions · state register']);
  if (data.terrain) choices.push(['terrain', 'Elevation bands']);
  choices.push(['regions', data.cropProduction ? `${data.cropProduction.year} recorded harvest by region` : 'Regional statistics']);
  if (!choices.some(([id]) => id === state.cropLayer)) state.cropLayer = Object.keys(layers)[0] || 'regions';
  const [field, select] = makeField('Crop map layer', 'crop-map-layer', choices, state.cropLayer);
  field.classList.add('landscape-control');
  select.addEventListener('change', () => {
    const activityChanged = (state.cropLayer === 'activity') !== (select.value === 'activity');
    state.cropLayer = select.value;
    cropControls();
    render();
    if (activityChanged) {
      areaBounds = cropExtent();
      maps[0].fitBounds(areaBounds, { padding: 48, duration: 300 });
    }
  });
  panel.append(grid, field);
  if (state.cropLayer === 'activity') {
    grid.hidden = true;
    return;
  }
  if (state.cropLayer === 'budget') panel.append(cropBudgetInputs(layers.yieldIrrigated.units));
  if (state.cropLayer === 'orchard') {
    if (!records.some(record => record.id === state.cultivar)) state.cultivar = records[0].id;
    const [varietyField, variety] = makeField('Cultivar', 'cultivar-picker',
      records.map(record => [record.id, record.rootstock ? `${record.cultivar} · ${record.rootstock}` : record.cultivar]), state.cultivar);
    variety.addEventListener('change', () => { state.cultivar = variety.value; render(); });
    panel.append(varietyField);
  }
  if (data.cropIndex && state.site) {
    const comparison = document.createElement('details');
    comparison.className = 'screen-inputs crop-comparison';
    comparison.open = state.compareCrops;
    const heading = document.createElement('summary');
    heading.textContent = 'Compare crops at this site';
    const results = document.createElement('div');
    results.id = 'crop-comparison';
    comparison.append(heading, results);
    comparison.addEventListener('toggle', () => {
      state.compareCrops = comparison.open;
      renderCropComparison();
    });
    panel.append(comparison);
  }
  const group = document.createElement('details');
  group.className = 'screen-inputs';
  group.open = Object.keys(state.factors).length > 0;
  const title = document.createElement('summary');
  title.textContent = 'Add local evidence';
  group.append(title);
  const crop = data.crops.crops.find(value => value.id === state.crop);
  if (!crop) return;
  for (const [key, label] of [['climate','Climate'], ['soil','Soil and salinity'], ['water','Reliable irrigation or rainfall'], ['terrain','Terrain']]) {
    const [field, select] = makeField(label, `screen-${key}`,
      [['unknown','Unknown'],['yes','Meets requirement'],['conditional','Needs mitigation'],['no','Does not meet requirement']], state.factors[key]);
    const hint = document.createElement('small');
    hint.textContent = en(crop.screeningCriteria[key]);
    hint.className = 'screen-criteria';
    field.append(hint);
    select.addEventListener('change', () => { state.factors[key] = select.value; render(); });
    group.append(field);
  }
  panel.append(group,waterCalculator(crop));
}

function cultivarRecords() {
  return data.orchardRegister?.records?.filter(record => record.crop === state.crop) || [];
}

const cropLayerLabels = {
  rainfed: 'Rainfed suitability', irrigated: 'Suitability with irrigation',
  water: 'Modeled irrigation requirement', climate: 'Seasonal climate water deficit',
  yieldRainfed: 'Modeled output density · rainfed', yieldIrrigated: 'Modeled output density · irrigated'
};
function cropMapLayers(crop) {
  const zones = data.cropZones?.crops?.[crop] || {};
  const climate = data.cropClimate?.layer;
  return Object.fromEntries(Object.entries({ ...zones, climate }).filter(([, layer]) => layer?.overlay).map(([key, layer]) =>
    [key, { ...layer, label: layer.label || cropLayerLabels[key] }]));
}

const cropGrids = new Map();
function cropGridValues(layer) {
  const path = layer?.grid?.values;
  if (!path) return null;
  const cached = cropGrids.get(path);
  if (cached !== undefined) return cached;
  cropGrids.set(path, null);
  optional(path).then(result => {
    cropGrids.set(path, Array.isArray(result) ? result : result?.values ?? null);
    if (state.view === 'crops' && Object.values(cropMapLayers(state.crop)).some(layer => layer.grid?.values === path)) render();
  });
  return null;
}

function cropCellLabel(layer) {
  if (!state.site || !layer) return null;
  const value = sampleCropGrid(layer.grid, cropGridValues(layer), state.site);
  if (!real(value)) return null;
  if (layer.units === 'class') return layer.classes?.find(item => String(item.code) === String(value))?.label || String(value);
  return `${display.format(value)}${layer.units ? ` ${layer.units}` : ''}`;
}

const cropComparisonRows = new Map();
function renderCropComparison() {
  const panel = el('crop-comparison');
  if (!panel || !state.compareCrops) return;
  const index = data.cropIndex;
  const cell = locateCropCell(index, state.site);
  if (!cell || !index.rows.includes(cell.row)) {
    panel.textContent = 'No modeled crop comparison is available for this cell.';
    return;
  }
  if (!cropComparisonRows.has(cell.row)) {
    cropComparisonRows.set(cell.row, undefined);
    optional(`data/crop-zones/site-index/${cell.row}.json`).then(row => {
      if (!row) {
        cropComparisonRows.delete(cell.row);
        if (panel.isConnected) panel.textContent = 'Comparison data could not be loaded. Reopen this panel to retry.';
        return;
      }
      cropComparisonRows.set(cell.row, row);
      if (state.view === 'crops') renderCropComparison();
    });
  }
  const row = cropComparisonRows.get(cell.row);
  if (row === undefined) {
    panel.textContent = 'Loading crop comparison…';
    return;
  }
  const entries = row?.[cell.column];
  if (!entries?.length) {
    panel.textContent = 'No comparable irrigated crop meets the modeled moderate-suitability class at this cell.';
    return;
  }
  const heading = document.createElement('p');
  heading.className = 'screen-criteria';
  heading.textContent = 'GAEZ irrigated crops rated moderate or better, ordered by modeled net water per crop cycle. Output units vary by crop.';
  const table = document.createElement('table');
  table.className = 'crop-table';
  const head = table.createTHead().insertRow();
  for (const label of ['Crop', 'Net water', 'Output density']) {
    const cell = document.createElement('th');
    cell.scope = 'col';
    cell.textContent = label;
    head.appendChild(cell);
  }
  const body = table.createTBody();
  for (const [crop, rating, water, output] of entries) {
    const cropLayers = data.cropZones.crops[crop];
    const name = data.cropZones.cropNames[crop];
    const suitability = cropLayers.irrigated.classes.find(item => item.code === rating)?.label.split(' : ').at(-1) || '';
    const line = body.insertRow();
    line.insertCell().textContent = `${name} · ${suitability}`;
    line.insertCell().textContent = `${display.format(water)} mm`;
    line.insertCell().textContent = `${display.format(output)} ${index.units[crop]}`;
  }
  panel.replaceChildren(heading, table);
}

function matchingBudgetGrid({ irrigated, water, yieldIrrigated }) {
  const grids = [irrigated?.grid, water?.grid, yieldIrrigated?.grid];
  if (grids.some(grid => !grid)) return null;
  const [grid, ...others] = grids;
  return others.every(other => other.width === grid.width && other.height === grid.height &&
    String(other.bounds) === String(grid.bounds)) ? grid : null;
}

function cropBudgetInputs(outputUnit) {
  const inputs = document.createElement('div');
  inputs.className = 'grid-two';
  for (const [name, label] of [['water', 'Net water limit (mm/cycle)'], ['output', `Output target (${outputUnit})`]]) {
    const field = document.createElement('label');
    field.className = 'field';
    field.textContent = label;
    const input = document.createElement('input');
    input.type = 'number';
    input.min = '0';
    input.step = 'any';
    input.value = state.cropBudget[name] ?? '';
    input.addEventListener('input', () => {
      state.cropBudget[name] = Number.isFinite(input.valueAsNumber) && input.valueAsNumber >= 0 ? input.valueAsNumber : null;
      render();
    });
    field.append(input);
    inputs.append(field);
  }
  return inputs;
}

let cachedBudgetLayer;
function buildCropBudgetMap(layers) {
  const { water, output } = state.cropBudget;
  const description = 'Set a net irrigation limit and a modeled output target to compare the same historical GAEZ grid cells.';
  const notes = 'Green cells meet both targets. Modeled output is per hectare of the entire cell. Local water supply and field conditions require verification.';
  const label = 'Water budget and output targets';
  const classes = [...cropBudgetClasses, {label: 'No data', color: '#a5a8a0'}];
  if (!real(water) || !real(output)) return {label, description};
  const key = `${state.crop}:${water}:${output}`;
  if (cachedBudgetLayer?.key === key) return cachedBudgetLayer;
  const grid = matchingBudgetGrid(layers);
  if (!grid) return {label, description};
  const [suitability, irrigation, yieldValues] = [layers.irrigated, layers.water, layers.yieldIrrigated].map(cropGridValues);
  const { bounds, width, height } = grid;
  if (![suitability, irrigation, yieldValues].every(values => values?.length === width * height)) {
    return {label, description: 'Loading aligned historical crop model values…'};
  }
  const image = document.createElement('canvas');
  const scale = 4;
  image.width = width * scale;
  image.height = height * scale;
  const context = image.getContext('2d');
  const [, south, , north] = bounds;
  const projection = latitude => Math.log(Math.tan(Math.PI / 4 + latitude * Math.PI / 360));
  const top = projection(north);
  const extent = top - projection(south);
  for (let row = 0; row < height; row++) {
    const y = index => Math.round(image.height * (top - projection(north - index * (north - south) / height)) / extent);
    const y0 = y(row), y1 = y(row + 1);
    for (let column = 0; column < width; column++) {
      const i = row * width + column;
      const category = cropBudgetClass(suitability[i], irrigation[i], yieldValues[i], water, output);
      if (category === null) continue;
      context.fillStyle = cropBudgetClasses[category].color;
      context.fillRect(column * scale, y0, scale, y1 - y0);
    }
  }
  cachedBudgetLayer = {key, label, classes, description: notes, bounds, overlay: image.toDataURL()};
  return cachedBudgetLayer;
}

function waterCalculator(crop) {
  const details = document.createElement('details');
  details.className = 'screen-inputs';
  const title = document.createElement('summary');
  title.textContent = 'Estimate irrigation demand';
  details.append(title);
  const fields = document.createElement('div');
  fields.className = 'grid-two';
  const inputs = {};
  for (const [key,name,limit] of [['eto','Local reference ET₀ (mm)',2000],['rainfall','Effective rain (mm)',2000],
    ['hectares','Field area (ha)',100000],['efficiency','Irrigation efficiency (%)',100]]) {
    const field=document.createElement('label');
    field.className='field';
    field.textContent=name;
    const input=document.createElement('input');
    input.type='number'; input.min='0'; input.max=limit; input.step='any';
    field.append(input);
    fields.append(field);
    inputs[key]=input;
  }
  const output=document.createElement('output');
  output.className='status';
  const guidance=`Enter values from the same midseason period. Reference Kc ${crop.water.kcMid}.`;
  output.textContent=guidance;
  const recalculate=()=>{
    const values=Object.fromEntries(Object.entries(inputs).map(([key,input])=>[key,input.valueAsNumber]));
    const estimate=estimateIrrigation({...values,kc:crop.water.kcMid,efficiency:values.efficiency/100});
    output.textContent=estimate ? `Estimated demand: ${display.format(estimate.grossCubicMetres)} m³ · ${display.format(estimate.netMm)} mm net irrigation.` : guidance;
  };
  for (const input of Object.values(inputs)) input.addEventListener('input',recalculate);
  const context=document.createElement('small');
  context.className='screen-criteria';
  context.textContent=`${en(crop.water.context)} The estimate excludes changes in stored soil water and any salinity-leaching requirement.`;
  details.append(fields,output,context);
  return details;
}

function selectRegion(code) {
  if (!code || code === state.region) return;
  state.region = code;
  state.site = null;
  state.factors = {};
  cropControls();
  render();
}

const harvestPalette = ['#e1ead9', '#9cc287', '#54985f', '#156841'];
const harvestNumber = new Intl.NumberFormat('en', { maximumFractionDigits: 6 });

function harvestMap(record) {
  const maximum = Math.max(0, ...Object.values(record?.values || {}).filter(real));
  const step = maximum / 3;
  const stepped = value => real(value) ? harvestPalette[value === 0 ? 0 : Math.min(3, Math.ceil(value / step))] : statuses.unknown;
  const legend = [{ color: harvestPalette[0], label: '0 kt recorded' }];
  if (step > 0) {
    for (let i = 1; i <= 3; i++) {
      legend.push({ color: harvestPalette[i], label: `>${harvestNumber.format(step * (i - 1))} to ${harvestNumber.format(step * i)} kt` });
    }
  }
  legend.push({ color: statuses.unknown, label: 'No matching data' });
  return { stepped, legend };
}

function cropExtent() {
  const bounds = state.cropLayer === 'activity' && data.cropActivity?.districtBounds;
  return bounds ? [bounds.slice(0, 2), bounds.slice(2)] : countryExtent;
}

function cropLegend(classes) {
  el('map-key').replaceChildren(...classes.map(item => {
    const row = document.createElement('div');
    const dot = document.createElement('span');
    dot.className = 'candidate-key';
    dot.style.background = item.color;
    row.append(dot, item.label || item.name);
    return row;
  }));
}

function renderCropActivity() {
  const report = data.cropActivity;
  const district = data.forestOptions.find(study => study.base === districtPath);
  setGeo(maps[0], 'area', district?.manifest.aoi);
  setImages(maps[0], [{url: report.overlay, corners: corners(...report.bounds)}]);
  el('scope').textContent = 'Bo‘stonliq district';
  el('heading').textContent = report.label;
  el('description').textContent = `${report.season} · ${report.gridMeters} m analysis grid`;
  el('map-badge').textContent = report.label;
  cropLegend(report.classes);
  renderMetrics(report.classes.map(item => [item.label, `${display.format(item.hectares)} ha`]));
  el('evidence').textContent = `${report.description} Click a location to inspect its mapped land cover and seasonal evidence.`;
  const dates = report.observations.flatMap(period => period.dates.map(entry => entry.date)).sort();
  detail(`${dates.length} contributing observation dates · ${dates[0]} to ${dates.at(-1)}.`);
  method(report.method, [[report.source, report.sourceUrl], ['ESA WorldCover 2021', report.referenceUrl]]);
  exportLinks([['Crop activity (GeoTIFF)', report.raster], ['Observation dates and method (JSON)', activityPath]]);
}

async function inspectCropActivity(position) {
  const request = ++inspectionRequest;
  const report = data.cropActivity;
  const reference = data.landClasses;
  inspectionDetails('Selected location', [['Coordinates', coordinateLabel(position)], ['Layers', 'Reading map cells…']], 'site-details');
  const [activityPixel, referencePixel] = await Promise.all([
    readMapPixel(report.overlay, report.bounds, position).catch(() => null),
    reference?.raster ? readMapPixel(reference.raster, reference.bounds, position).catch(() => null) : null
  ]);
  if (request !== inspectionRequest) return;
  const activity = activityAtPixel(activityPixel, report.classes);
  const cover = landCoverLabel(referencePixel?.[0]);
  const seasonalClass = activity?.label || (cover && cover !== 'Cropland' ? 'Outside the mapped cropland mask' : 'No seasonal classification available');
  const rows = [
    ['Coordinates', coordinateLabel(position)],
    ['Land cover · 2021', cover || 'No reference class available'],
    [report.season, seasonalClass]
  ];
  if (activity?.code === 2) rows.push(['Interpretation', 'A weak seasonal signal alone cannot establish that the field is fallow.']);
  inspectionDetails('Selected location', rows, 'site-details');
  setGeo(maps[0], 'site', {type:'Feature', geometry:{type:'Point', coordinates:position},
    properties:{color:activity?.color || '#546d78'}});
}

function renderCrop() {
  if (state.cropLayer === 'activity' && data.cropActivity?.overlay) return renderCropActivity();
  const crop = data.crops?.crops.find(item => item.id === state.crop);
  if (!cropCatalog().has(state.crop)) {
    setImages(maps[0], []);
    el('evidence').textContent = 'Crop reference data are loading.';
    return;
  }
  const region = data.crops.regions[state.region];
  const status = evaluateCropScreen(state.factors);
  if (state.site) setGeo(maps[0], 'site', {type:'Feature', geometry:{type:'Point',coordinates:state.site}, properties:{color:statuses[status]}});
  const layers = cropMapLayers(state.crop);
  const budget = state.cropLayer === 'budget' ? buildCropBudgetMap(layers) : null;
  const mapped = layers[state.cropLayer];
  const layer = mapped || (budget?.overlay ? budget : null) || (state.cropLayer === 'terrain' ? data.terrain : null);
  const cultivar = state.cropLayer === 'orchard' ? cultivarRecords().find(record => record.id === state.cultivar) : null;
  const harvest = data.cropProduction?.crops?.[state.crop];
  const statisticMap = state.cropLayer === 'regions' && data.cropProduction ? harvestMap(harvest) : null;
  if (layer) {
    const { bounds, overlay, classes } = layer;
    setImages(maps[0], [{url:overlay,corners:corners(...bounds)}]);
    el('map-badge').textContent = layer.label || 'Elevation bands';
    cropLegend(classes);
  } else {
    setImages(maps[0], []);
    if (cultivar) {
      el('map-badge').textContent = `${cultivar.cultivar} · registered regions`;
      el('map-key').innerHTML = '<div><span class="candidate-key" style="background:#21864a"></span> Listed region <span class="candidate-key" style="background:#a5a8a0"></span> Other region</div>';
    } else if (statisticMap) {
      el('map-badge').textContent = harvest ? `${data.cropProduction.year} · ${harvest.title}` : `${data.cropProduction.year} · no matching harvest series`;
      const legend = harvest ? statisticMap.legend : statisticMap.legend.slice(-1);
      for (const { color, label } of legend) {
        const row = document.createElement('div');
        const dot = document.createElement('span');
        dot.className = 'candidate-key';
        dot.style.background = color;
        row.append(dot, label);
        el('map-key').append(row);
      }
    }
  }
  setGeo(maps[0], 'regions', { ...data.boundaries, features: data.boundaries.features.map(feature => ({
    ...feature, properties: { ...feature.properties, fill: layer ? 'transparent' :
      statisticMap ? statisticMap.stepped(harvest?.values[feature.properties.code]) :
        cultivar?.regions.includes(feature.properties.code) ? statuses.suitable : statuses.unknown }
  })) });
  setGeo(maps[0], 'area', data.boundaries.features.find(feature => feature.properties.code === state.region));
  const production = data.cropProduction ? harvest?.values[state.region] : region?.productionKt?.[state.crop];
  const productionYear = data.cropProduction?.year ?? data.crops.year;
  const irrigated = region?.irrigatedSownHa;
  const regionListed = cultivar?.regions.includes(state.region);
  renderMetrics([...(mapped ? [[mapped.label, cropCellLabel(mapped) ?? '—']] : []),
    ...(cultivar ? [['Cultivar register', regionListed ? 'Listed region' : 'Outside listed regions']] : []),
    ...(crop ? [['Local site screening', en(data.crops.status[status].name)]] : []),
    ...(real(production) ? [[`${productionYear} ${harvest?.title.toLowerCase() || 'harvest'}`, `${harvestNumber.format(production)} kt`]] : []),
    ['Irrigated sown area', real(irrigated) ? `${display.format(irrigated)} ha` : '—']]);
  const origin = state.cropLayer === 'climate' ? data.cropClimate : data.cropZones;
  const cropMapStatus = data.cropZones?.crops?.[state.crop] ? '' : 'Crop-specific suitability requires local site evidence.';
  const harvestDetail = statisticMap && (harvest ? `Recorded regional harvest in thousand tonnes. ${harvest.note || ''}` : 'A matching regional harvest series is unavailable for this crop.');
  const layerDetail = harvestDetail || budget?.description || (mapped ? mapped.description || origin?.method || 'Select a grid cell to inspect the model estimate.' :
    cultivar ? `${data.orchardRegister.year} state register · ${cultivar.cultivar} · regional recommendations. Check cultivar and site conditions for field planting.` : '');
  el('evidence').textContent = [layerDetail, cropMapStatus, crop && en(data.crops.status[status].description)].filter(Boolean).join(' ');
  el('evidence').dataset.state = status === 'unsuitable' ? 'error' : '';
  el('evidence').style.borderLeft = `4px solid ${statuses[status]}`;
  const scenario = [['rainfed', 'Rainfed'], ['irrigated', 'Irrigated'], ['water', 'Net water'],
    ['yieldRainfed', 'Rainfed output density'], ['yieldIrrigated', 'Irrigated output density']].flatMap(([key,label]) => {
    const value = cropCellLabel(layers[key]);
    return value === null ? [] : [`${label} ${value}`];
  });
  detail([
    state.site && `Site ${state.site[1].toFixed(4)}° N, ${state.site[0].toFixed(4)}° E.`,
    scenario.length > 0 && `${scenario.join(' · ')}.`,
    en(crop?.requirement)
  ].filter(Boolean).join(' '));
  const sources = Object.values(data.crops.sources).map(source => [en(source.title), source.url]);
  if ((mapped || budget) && origin) sources.unshift([origin.source, origin.sourceUrl]);
  if (cultivar) sources.unshift([data.orchardRegister.source, cultivar.sourceUrl || data.orchardRegister.sourceUrl]);
  if (harvest) sources.unshift([`${productionYear} ${harvest.title.toLowerCase()} · ${data.cropProduction.source}`, harvest.sourceUrl]);
  sources.push(['FAO irrigation water needs', 'https://www.fao.org/4/s2022e/s2022e08.htm']);
  if (data.terrain) sources.unshift([data.terrain.source, data.terrain.sourceUrl]);
  method('Regional crop production describes where crops were harvested. Elevation shows lowland, mid-elevation and high-elevation context. Site suitability uses local climate, soil, terrain, and reliable water. A vegetation index cannot determine irrigation availability.', sources);
  exportLinks([...(mapped?.raster ? [[`${mapped.label} (GeoTIFF)`, mapped.raster]] : []),
    ...(harvest ? [['Recorded regional harvest (JSON)', 'data/crop-production.json']] : []), ['Crop evidence (JSON)', 'data/crops.json']]);
  renderCropComparison();
}

function renderForest(a, b) {
  const { base, manifest, loss } = data.forest;
  const before = Number(a.id), after = Number(b.id);
  const kind = el('forest-layer').value;
  const modelLayers = kind === 'model_cover' && manifest.mode === 'pilot' ? data.modelLayers?.tiles : null;
  for (const [side, year] of [before, after].entries()) {
    const frames = modelLayers ? modelLayers.flatMap(tile => {
      const url = tile.frames?.[year]?.cover;
      return url ? [{ url, corners: corners(...tile.bounds) }] : [];
    }) : manifest.tiles.flatMap(tile => {
      const image = tile.frames?.[year]?.[kind];
      return image ? [{ url: studyAsset(base, image, manifest), corners: corners(...tile.bounds) }] : [];
    });
    setImages(maps[side], frames);
    setGeo(maps[side], 'area', manifest.aoi);
  }
  if (!loss) {
    renderMetrics([[`${before} clear coverage`, `${show(manifest.usable_pct_by_year?.[before], 1)}%`],
      [`${after} clear coverage`, `${show(manifest.usable_pct_by_year?.[after], 1)}%`]]);
    el('evidence').textContent = data.forest.loading ? 'Loading candidate polygons…' : 'Candidate polygons are unavailable for this area.';
    method('July–August Sentinel‑2 composites on a 10 m grid.');
    exportLinks([['Forest cover (GeoTIFF)', base + manifest.forest_raster]]);
    return;
  }
  const includeWater = el('show-water-candidates').checked;
  const waterRecord = id => data.forest.waterAudit?.patches?.[id];
  const dominatedByWater = feature => waterRecord(feature.properties.id)?.both_months_water_fraction_of_candidate >= 0.90;
  const interval = loss.features.filter(({ properties }) => properties.year > before && properties.year <= after);
  const features = includeWater ? interval : interval.filter(feature => !dominatedByWater(feature));
  const annotated = features.map(feature => {
    const water = waterRecord(feature.properties.id);
    if (!water) return feature;
    return { ...feature, properties: { ...feature.properties,
      baselineWaterScreen: dominatedByWater(feature),
      baselineWaterFraction: water.both_months_water_fraction_of_candidate } };
  });
  const excluded = interval.length - features.length;
  setGeo(maps[1], 'patches', { ...loss, features: annotated });
  visibleCandidates = annotated;
  if (modelLayers) {
    el('map-badge').textContent = 'Tree-cover model score';
    el('map-key').insertAdjacentHTML('afterbegin', '<div><b>Tree-cover score</b></div><div class="legend-bar" style="background:linear-gradient(90deg,#e9e7d3,#0f5b33)"></div><div class="legend-scale"><span>Low</span><span>High</span></div>');
  }
  if (includeWater && features.some(dominatedByWater)) {
    const row = document.createElement('div');
    row.innerHTML = '<span class="candidate-key" style="background:#42839b"></span> ≥90% baseline water';
    el('map-key').append(row);
  }
  if (features.length) {
    const largest = choices => choices.reduce((best, next) => next.properties.area > best.properties.area ? next : best);
    const persistent = features.filter(feature => feature.properties.temporal_evidence === 'persistent decline');
    visibleCandidate = largest(persistent.length ? persistent : features);
    el('focus-candidate').hidden = false;
  }
  const hectares = features.reduce((total, feature) => total + Number(feature.properties.area || 0), 0);
  renderMetrics([['Potential loss', `${hectares.toFixed(2)} ha`, 'loss'], ['Candidate patches', display.format(features.length)],
    [`${before} clear coverage`, `${show(manifest.usable_pct_by_year?.[before], 1)}%`],
    [`${after} clear coverage`, `${show(manifest.usable_pct_by_year?.[after], 1)}%`]]);
  const manual = manifest.manual || data.model?.manualValidation;
  const modelAgreement = data.model?.loss?.test;
  const manualText = manual?.status === 'reviewed' ?
    `Manual review · Precision ${show(manual.precision, 2)} · Recall ${show(manual.recall, 2)} · F1 ${show(manual.f1, 2)}.` :
    `Independent validation pending (${manual?.reviewed ?? 0}/${manual?.minimum ?? 50} reviewed points).`;
  const referenceLabel = data.model?.loss?.reference;
  const errorInterval = data.holdout?.loss?.spatial_resampling?.['2000']?.intervals?.f1?.interval;
  const confidence = Array.isArray(errorInterval) ? ` (95% spatial resampling range ${errorInterval.map(percent).join('–')})` : '';
  const agreement = modelAgreement?.n ? ` The experimental loss model had F1 ${percent(modelAgreement.f1)}${confidence} against ${referenceLabel || 'the reference map'} on held-out samples.` : '';
  const broaderHoldout = data.forest.base === districtPath ? data.districtModelHoldout : null;
  const transfer = broaderHoldout || data.retraining?.loss;
  const transferText = broaderHoldout?.n ? ` The experimental models were evaluated on ${display.format(transfer.n)} mapped tree transitions across ${transfer.spatialBlocks} previously unused spatial blocks. The issued model kept higher F1. Its training included the test years in other locations.` :
    transfer?.n ? ` On a separate northern check, most eligible samples came from one tile.` : '';
  const isDistrictEndpoint = manifest.mode !== 'pilot' && before === 2018 && after === 2025;
  const pairedCoverage = manifest.paired_2018_2025_pct;
  const progress = isDistrictEndpoint && real(pairedCoverage) ?
    ` Both endpoints are clear over ${show(pairedCoverage, 2)}% of the district.${real(manifest.all_years_observed_pct) ? ` All eight summers have clear observations over ${show(manifest.all_years_observed_pct, 2)}%.` : ''}` :
    isPartial(manifest) ? ' Coverage is partial. Candidate area only includes observed pixels.' : '';
  const last = manifest.years.at(-1);
  const endpointArea = after === last ? features.reduce((total, feature) =>
    total + (feature.properties.year === last ? Number(feature.properties.area || 0) : 0), 0) : 0;
  const endpoint = endpointArea > 0 ? ` ${display.format(endpointArea)} ha first flagged in ${last} await a later observation.` : '';
  const waterNote = excluded > 0 ?
    ` Hid ${plural(excluded, 'candidate')} with ≥90% water in both July and August 2018 on independent Landsat maps.` : '';
  el('evidence').textContent = `${manualText}${agreement}${progress}${endpoint}${waterNote}`;
  const causeCoverage = data.forest.causeEstimates?.counts;
  if (causeCoverage) {
    const count = (causeCoverage.dated || 0) + (causeCoverage.seasonal || 0);
    const status = document.createElement('p');
    status.textContent = `Model classes for ${display.format(count)} patches. Click a patch to see its class and evidence.`;
    el('evidence').append(status);
  }
  const recorded = data.hansen?.scopes[manifest.mode === 'pilot' ? 'pilot' : 'district'];
  const hansen = data.forest.hansen || (manifest.mode === 'pilot' || recorded?.paired_coverage_pct === manifest.paired_2018_2025_pct ? recorded : null);
  const crossCheck = hansen ? ` Hansen product agreement: ${hansen.tp} shared positive cells across ${display.format(hansen.n)} comparable cells, F1 ${percent(hansen.f1)}.` : '';
  const burnEvidence = data.forest.burnEvidence;
  const burnCheck = burnEvidence ? ' District fire evidence links accepted MODIS burn dates to candidate polygons from this release.' :
    data.burn ? ` MODIS burned-area evidence was checked across ${data.burn.observedMonths.length} available source months.` : '';
  const firms = data.forest.firms;
  const firmsNote = firms?.counts ? ` NASA FIRMS recorded thermal detections near ${display.format(firms.counts.candidatesWithComparisonWindowHotspotContext)} candidates during their comparison windows. ${display.format(firms.counts.comparisonWindowCentroidInsideCandidates)} contained a detection centre. The cause of each candidate still needs confirmation.` : '';
  const recentCheck = data.monitor?.status === 'insufficient_recent_observations' ?
    ' The pilot alert monitor found too few clear recent observations to assess new candidates.' : '';
  const waterSource = data.forest.waterAudit?.reference;
  const landsat = data.forest.landsat;
  const preview = base === districtPath ? ' The district preview samples the analysis on an 80 m grid. The downloadable district rasters use the 10 m analysis grid.' : '';
  const causeNote = causeCoverage ? ' The experimental cause models were trained on DISFOR reference data. Explanations show how inputs raised or lowered the chosen class score along the fitted model’s tree paths. Dated estimates use the same Sentinel‑2 tile and orbit. Seasonal estimates have limited support. Model scores are uncalibrated.' : '';
  method(`July–August Sentinel‑2 L2A composites on a 10 m grid.${preview} The forest mask and an NDVI drop of at least ${manifest.ndvi_drop ?? 0.18} identify candidates of at least ${manifest.min_area_ha ?? 0.1} ha. Additional clear summers can change the estimated first year. Forest loss and its cause require independent checks.${causeNote}${crossCheck}${burnCheck}${firmsNote}${recentCheck}${transferText}`, [
    ['Copernicus Sentinel‑2 L2A', 'https://dataspace.copernicus.eu/explore-data/data-collections/sentinel-data/sentinel-2'],
    ['Hansen Global Forest Change', 'https://glad.earthengine.app/view/global-forest-change'],
    ['Observation provenance', `${base}manifest.json`],
    ...(causeCoverage ? [['DISFOR reference labels', 'https://huggingface.co/datasets/JR-DIGITAL/DISFOR']] : []),
    ...(landsat?.report ? [[`Landsat images for ${landsat.points} current blinded points`, landsatPath + landsat.report]] : []),
    ...(landsat?.supplementReport ? [[`Alternate-date quality review · ${landsat.supplementQualityReady} points`, landsatPath + landsat.supplementReport]] : []),
    ...(base === districtPath && landsat?.report !== '193b500ce6e1f15c7/index.html' ?
      [['Archived Landsat views for 80 blinded points', landsatPath + '193b500ce6e1f15c7/index.html']] : []),
    ...(base === districtPath ? [
      ['2026 follow-up of three archived candidates', contextPath + 'temporal-follow-up/report.html'],
      ['Archived Sentinel‑2 follow-up of five hotspots', contextPath + 'firms-spectral-followup/edb03fef601dfdd1/report.html']] : []),
    ...(firms?.report ? [['NASA FIRMS dated hotspot context', firmsPath + firms.report]] : []),
    ...(waterSource ? [[`2018 surface-water reference · ${waterSource.attribution}`, waterSource.official_url]] : [])
  ]);
  forestValidationTable(transfer, broaderHoldout ? 'Loss-model agreement in new district locations' : 'Loss-model agreement on the northern holdout');
  protectedAreaTable(data.forest.protectedSummary, before, after);
  selectedExport = URL.createObjectURL(new Blob([JSON.stringify({ ...loss, features: annotated })], { type: 'application/geo+json' }));
  const validation = manifest.validation_sample ? base + manifest.validation_sample :
    manifest.mode === 'pilot' ? base + 'validation-points.csv' : 'data/forest/district-validation-points.csv';
  exportLinks([['Forest cover (GeoTIFF)', base + manifest.forest_raster],
    ['Selected map (GeoJSON)', selectedExport], ['Original annual candidates (CSV)', base + 'annual.csv'],
    ['Validation points (CSV)', validation], ...(hansen ? [['Hansen cross-check (JSON)',
      data.forest.hansen ? base + manifest.hansen_report : 'data/forest/hansen-agreement.json']] : []),
    ...(causeCoverage ? [['Cause estimates (JSON)', causeIndexPaths[base]]] : []),
    ...(data.forest.waterAudit ? [['Baseline water audit (JSON)', waterAuditPath],
      ['Baseline water observations (GeoTIFF)', contextPath + data.forest.waterAudit.raster],
      ['Original candidates (GeoJSON)', base + manifest.loss_geojson]] : []),
    ...(data.forest.protectedSummary ? [['Annual area by protected boundary (CSV)', contextPath + 'protected-area-annual.csv']] : []),
    ...(data.holdout ? [['Model holdout audit (JSON)', 'data/model-holdout-audit.json']] : []),
    ...(data.retraining ? [['Retraining and transfer audit (JSON)', 'data/model-transfer-audit.json']] : []),
    ...(broaderHoldout ? [['District holdout model audit (JSON)', 'data/model-district-holdout.json']] : []),
    ...(burnEvidence ? [['District burned-area evidence (JSON)', burnEvidence.url]] :
      data.burn ? [['Burned-area evidence (JSON)', 'data/forest/burn-evidence.json']] : []),
    ...(data.monitor ? [['Recent acquisition check (JSON)', 'data/monitor.json']] : [])]);
  el('exports').children[1].download = `falakus-${before}-${after}.geojson`;
  const chartCandidates = includeWater ? loss.features : loss.features.filter(feature => !dominatedByWater(feature));
  const totals = manifest.years.slice(1).map(year => [year, chartCandidates.reduce((total, feature) =>
    total + (feature.properties.year === year ? Number(feature.properties.area || 0) : 0), 0)]);
  trend('Annual candidate area · hectares', totals, [0, Math.max(...totals.map(x => x[1]), 1)]);
}

function renderWorldCover() {
  const reference = data.worldcover;
  setImages(maps[0], [{url:reference.overlay,corners:corners(...reference.bounds)}]);
  setGeo(maps[0], 'area', data.forest.manifest.aoi);
  el('map-badge').textContent = '2021 ESA WorldCover tree cover';
  el('map-key').innerHTML = '<div><span class="candidate-key" style="background:#1c6a3a"></span> Tree cover</div><div><span class="candidate-key" style="background:#d7d3b2"></span> Other land cover</div>';
  renderMetrics([['Tree cover', `${display.format(reference.tree_cover_ha)} ha`],
    ['District area', `${display.format(reference.district_area_ha)} ha`],
    ['Reference coverage', `${show(reference.coverage_pct,1)}%`]]);
  el('evidence').textContent = 'Full district · ESA WorldCover 2021 class 10 on the 10 m grid.';
  method(reference.attribution, [[reference.source, reference.citation]]);
  exportLinks([['2021 tree cover (GeoTIFF)', reference.download]]);
}

function renderWaterScreenedCover(screen) {
  const audit = data.forest.waterAudit;
  setImages(maps[0], [{url:contextPath + screen.preview,corners:corners(...screen.bounds)}]);
  setGeo(maps[0], 'area', data.forest.manifest.aoi);
  el('map-badge').textContent = '2018 forest cover · baseline water screened';
  el('map-key').innerHTML = '<div><span class="candidate-key" style="background:#1a6d41"></span> Estimated tree cover</div><div><span class="candidate-key" style="background:#d3c294"></span> Other observed cover</div>';
  renderMetrics([['Original modeled tree area', `${display.format(screen.raw_forest_area_ha)} ha`],
    ['After excluding observed water', `${display.format(screen.screened_forest_area_ha)} ha`],
    ['Area screened as water', `${display.format(screen.reduction_ha)} ha`]]);
  el('evidence').textContent = 'The 2018 Sentinel‑2 tree mask was screened against Landsat water observations from both July and August.';
  method('The screen changes tree cells to other observed cover where both historical Landsat months mapped water. All other classes and unknown areas are retained.',
    [[audit.reference.attribution + ' · Global Surface Water', audit.reference.official_url]]);
  exportLinks([['Screened 2018 forest cover (GeoTIFF)', contextPath + screen.raster],
    ['Original 2018 forest cover (GeoTIFF)', data.forest.base + data.forest.manifest.forest_raster],
    ['Baseline water audit (JSON)', waterAuditPath]]);
}

const terrainLabels = { slope: 'Terrain slope', aspect: 'Slope direction' };
function renderDistrictTerrain(kind, layer) {
  const terrain = data.districtTerrain;
  setImages(maps[0], [{ url: layer.overlay, corners: corners(...layer.bounds) }]);
  setGeo(maps[0], 'area', data.forest.manifest.aoi);
  el('map-badge').textContent = terrainLabels[kind];
  el('map-key').replaceChildren(...layer.classes.map(({ label, color }) => {
    const row = document.createElement('div');
    const dot = document.createElement('span');
    dot.className = 'candidate-key';
    dot.style.background = color;
    row.append(dot, label);
    return row;
  }));
  renderMetrics([['Usable slope coverage', `${show(terrain.coveragePct, 1)}%`],
    ['Median slope', `${show(terrain.medianSlope, 1)}°`],
    ['District slopes ≥35°', `${show(terrain.steepPct, 1)}%`]]);
  el('evidence').textContent = 'Copernicus GLO‑30 · 30 m terrain grid.';
  method(`${terrain.method} ${terrain.attribution}`, [[terrain.source, terrain.sourceUrl]]);
  exportLinks([['Elevation, slope and aspect (GeoTIFF)', terrain.raster]]);
}

function renderRecentAcquisitions() {
  const inventory = data.monitor.districtAvailability;
  const dates = [...(inventory.observationDates || [])].reverse();
  optionSet(el('acquisition-date'), dates.map(date => [date, date]), state.acquisitionDate);
  state.acquisitionDate = el('acquisition-date').value || null;
  const day = state.acquisitionDate;
  if (day && data.recentAcquisitions === undefined) {
    data.recentAcquisitions = null;
    optional('data/district-acquisitions.json').then(record => {
      data.recentAcquisitions = record || false;
      if (state.view === 'forest' && el('forest-layer').value === 'recent') render();
    });
  }
  const sceneList = data.recentAcquisitions?.scenes || inventory.scenes;
  const scenes = (sceneList || []).filter(scene => scene.observedAt.slice(0, 10) === day);
  const features = scenes.map(scene => ({
    type: 'Feature', geometry: scene.footprint,
    properties: { fill: '#537ab1', id: scene.id, cloud: scene.sceneCloudPercent }
  }));
  setImages(maps[0], []);
  setGeo(maps[0], 'regions', { type: 'FeatureCollection', features });
  setGeo(maps[0], 'area', data.forest.manifest.aoi);
  el('map-badge').textContent = 'Recent Sentinel‑2 acquisitions';
  el('map-key').innerHTML = '<div><span class="candidate-key" style="background:#537ab1"></span> Scene footprint</div>';
  const footprint = inventory.dailyFootprintCoveragePercent?.[day];
  const target = data.monitor.latestTargetEvidence;
  const targetCoverage = target?.observationDate === day && real(target.clearPixelCoveragePercent) ?
    `${show(target.clearPixelCoveragePercent, 1)}%` : '—';
  renderMetrics([['Acquisition date', day ?? '—'], ['Scenes on date', sceneList ? display.format(scenes.length) : '—'],
    ['District footprint coverage', real(footprint) ? `${show(footprint, 1)}%` : '—'],
    ['Clear coverage in the 1 km² pilot sample', targetCoverage]]);
  el('evidence').textContent = day && data.recentAcquisitions === null && !sceneList ? 'Loading scene footprints…' : day ?
    'The catalog shows where scenes were acquired. Clear-pixel measurements are available only for the fixed pilot sample.' :
    'No recent acquisition dates are available in this catalog check.';
  if (inventory.checkedAt) detail(`Catalog checked ${inventory.checkedAt.slice(0, 16).replace('T', ' ')} UTC.`);
  method('Sentinel‑2 scene footprints are clipped to Bo‘stonliq. The 20 m pilot sample excludes cloud and unusable pixels using the scene classification layer.',
    [['Sentinel‑2 source catalog', inventory.sourceCatalogue]]);
  exportLinks([['District acquisitions (JSON)', 'data/district-acquisitions.json'],
    ['Latest pilot sample (JSON)', 'data/latest-target-evidence.json']]);
}

function renderVegetation(a, b) {
  const { bounds, source, methodology } = state.period === 'eight' ? data.eight : data.vegetation;
  const [[south,west],[north,east]] = bounds;
  const paired = data.vegetation.comparisons?.find(value => same(value.earlier, a.id) && same(value.later, b.id));
  const showChange = Boolean(paired?.overlay && el('show-delta').checked);
  el('delta-field').hidden = !paired?.overlay;
  for (const [side, frame] of [a, b].entries()) {
    const url = side && showChange ? paired.overlay : frame.overlay || frame.image;
    setImages(maps[side], [{ url, corners: corners(west,south,east,north) }]);
    setGeo(maps[side], 'area', data.country);
  }
  setGeo(maps[0], 'regions', { ...data.boundaries, features: data.boundaries.features.map(feature => ({
    ...feature, properties: { ...feature.properties, fill: 'rgba(0,0,0,0)' }
  })) });
  if (showChange) {
    el('stamp-later').textContent = `${b.label} − ${a.label}`;
    el('map-key').innerHTML = '<div><b>NDVI change</b></div><div class="legend-bar" style="background:linear-gradient(90deg,#a44337,#f7eddc,#20877b)"></div><div class="legend-scale"><span>Decrease</span><span>Increase</span></div>';
  }
  const change = paired?.meanDelta;
  renderMetrics([['Earlier mean NDVI', show(a.meanNdvi, 3)], ['Later mean NDVI', show(b.meanNdvi, 3)],
    [paired ? 'Paired mean difference' : 'Later green share', paired ?
      (real(change) ? `${change >= 0 ? '+' : ''}${change.toFixed(3)}` : '—') : percent(b.greenShare)],
    ['Later clear coverage', percent(b.coverage)]]);
  const date = frame => frame.date ? `${frame.date}${frame.endDate ? ` to ${frame.endDate}` : ''}` : `${frame.season || 'Season'} ${frame.label}`;
  const gaps = state.period === 'monthly' && data.vegetation.unavailable?.length ? ` Archive gaps: ${data.vegetation.unavailable.join(', ')}.` : '';
  const freshness = state.period === 'eight' ? data.vegetationRefresh?.eightDay : data.vegetationRefresh;
  const refresh = freshness?.checkedAt ?
    `${freshness.status === 'archive_check_failed' ? 'Archive check failed' : 'Archive checked'} on ${freshness.checkedAt.slice(0, 10)} UTC.${freshness.latestObservationEnded ? ` Latest published observation ended ${freshness.latestObservationEnded}.` : ''}` : '';
  el('evidence').textContent = `Observations: ${date(a)} and ${date(b)}.${paired ? ` Shared clear coverage: ${percent(paired.coverage)}.` : ''}${gaps}`;
  method([methodology?.[state.period], methodology?.quality, methodology?.areas, source?.method, refresh.trim()].filter(Boolean).join(' ') ||
    'Quality-screened NASA MODIS vegetation index composites.',
    [[source?.name || 'NASA MODIS vegetation indices', source?.catalog || source?.doi]]);
  const links = [['NDVI series (JSON)', state.period === 'eight' ? 'data/vegetation-eight.json' : 'data/vegetation.json']];
  if (b.raster) links.push(['Later NDVI (GeoTIFF)', b.raster]);
  if (paired?.raster) links.push(['Paired change (GeoTIFF)', paired.raster]);
  exportLinks(links);
  const points = state.period === 'annual' ? sequence.map(x => [x.label, x.meanNdvi]) : sequence.slice(-36).map(x => [x.label, x.meanNdvi]);
  const values = points.map(x => x[1]).filter(real);
  trend('Mean NDVI over available periods', points, [Math.min(...values) - 0.01, Math.max(...values) + 0.01]);
}

function renderRadar(a, b) {
  const { corners: footprint, source, url, orbit, track, season } = data.radar;
  const change = data.radar.change.find(value => same(value.earlier, a.id) && same(value.later, b.id));
  const showChange = Boolean(change?.image && el('show-delta').checked);
  el('delta-field').hidden = !change?.image;
  for (const [side, frame] of [a, b].entries()) {
    setImages(maps[side], [{ url: side && showChange ? change.image : frame.image, corners: footprint }]);
    setGeo(maps[side], 'area', data.forest?.manifest.aoi);
  }
  if (showChange) {
    el('stamp-later').textContent = `${b.label} − ${a.label}`;
    el('map-key').innerHTML = '<div><b>VV ΔdB</b></div><div class="legend-bar" style="background:linear-gradient(90deg,#ba4a48,#efe9de,#2278a0)"></div><div class="legend-scale"><span>−6 dB</span><span>0</span><span>+6 dB</span></div>';
  }
  renderMetrics([['Earlier median VV', `${show(a.medianDb, 1)} dB`], ['Later median VV', `${show(b.medianDb, 1)} dB`],
    ['Median paired change', `${show(change?.medianDb, 1)} dB`], ['Paired coverage', percent(change?.coverage)]]);
  el('evidence').textContent = `${season} · ${orbit} relative orbit ${track} · ${a.observations.length} and ${b.observations.length} matching acquisitions.`;
  detail(`${a.label}: ${a.observations.map(x => x.date).join(', ')}. ${b.label}: ${b.observations.map(x => x.date).join(', ')}.`);
  method('RTC VV measures radar backscatter. Each season takes the median of valid observations in linear power, then converts to dB. Both dates need valid data to calculate change. Terrain, moisture, and vegetation structure can affect the signal.', [[source, url]]);
  exportLinks(change ? [['Paired ΔdB map (WebP)', change.image], ['Acquisition list (JSON)', 'data/radar.json']] : []);
}

function updateSplit() {
  const value = el('swipe').value;
  el('map-right').parentElement.style.setProperty('--swipe-position', `${value}%`);
  el('split-handle').setAttribute('aria-valuenow', value);
}

function connectSplitHandle() {
  const divider = el('split-rule');
  const handle = el('split-handle');
  const range = el('swipe');
  const move = value => {
    range.value = Math.max(Number(range.min), Math.min(Number(range.max), value));
    updateSplit();
  };
  const movePointer = event => {
    const rect = el('map').getBoundingClientRect();
    if (rect.width) move(Math.round(100 * (event.clientX - rect.left) / rect.width));
  };
  divider.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    event.preventDefault();
    handle.focus({ preventScroll: true });
    divider.setPointerCapture(event.pointerId);
    movePointer(event);
  });
  divider.addEventListener('pointermove', event => {
    if (divider.hasPointerCapture(event.pointerId)) movePointer(event);
  });
  handle.addEventListener('keydown', event => {
    const current = Number(range.value);
    const next = { ArrowLeft: current - 2, ArrowDown: current - 2, ArrowRight: current + 2,
      ArrowUp: current + 2, Home: Number(range.min), End: Number(range.max) }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    move(next);
  });
}

const outlookColors = [
  { max: -0.02, label: 'Below baseline by >0.02', color: '#a24b31' },
  { max: -0.005, label: 'Slightly below', color: '#e6ab77' },
  { max: 0.005, label: 'Near seasonal baseline', color: '#d8d4ba' },
  { max: 0.02, label: 'Slightly above', color: '#7ab079' },
  { max: Infinity, label: 'Above seasonal baseline by ≥0.02', color: '#17684a' }
];
const monthName = new Intl.DateTimeFormat('en', { month: 'short', year: 'numeric', timeZone: 'UTC' });
const displayMonth = value => monthName.format(new Date(`${value}-01T00:00:00Z`));

function outlookControls() {
  const report = data.outlook;
  optionSet(el('outlook-month'), report.periods.map(month => [month, displayMonth(month)]), state.outlookMonth);
  state.outlookMonth = el('outlook-month').value;
  optionSet(el('outlook-area'), Object.entries(report.areas).map(([code, area]) => [code, area.name]), state.outlookArea);
}

function renderOutlook() {
  const report = data.outlook;
  const period = state.outlookMonth;
  const area = report.areas[state.outlookArea];
  const prediction = area.outlook[period];
  const stats = area.evaluation[String(report.periods.indexOf(period) + 1)];
  const features = data.boundaries.features.map(feature => {
    const value = report.areas[feature.properties.code]?.outlook[period]?.delta;
    const fill = real(value) ? outlookColors.find(item => value < item.max).color : statuses.unknown;
    return {...feature, properties: {...feature.properties, fill}};
  });
  setImages(maps[0], []);
  setGeo(maps[0], 'regions', { ...data.boundaries, features });
  if (state.outlookArea !== 'UZ') {
    setGeo(maps[0], 'area', features.find(feature => feature.properties.code === state.outlookArea));
  }
  el('scope').textContent = area.name;
  el('map-badge').textContent = `${displayMonth(period)} · NDVI outlook`;
  const legendItems = [...outlookColors, { label: 'Insufficient clear history', color: statuses.unknown }];
  el('map-key').replaceChildren(...legendItems.map(({color,label}) => {
    const row = document.createElement('div');
    const mark = document.createElement('span');
    mark.className = 'candidate-key';
    mark.style.background = color;
    row.append(mark, label);
    return row;
  }));
  const interval = real(prediction?.lower) && real(prediction?.upper) ?
    `${show(prediction.lower, 3)}–${show(prediction.upper, 3)}` : '—';
  renderMetrics([['Estimated NDVI', show(prediction?.ndvi,3)], ['Seasonal baseline', show(prediction?.seasonalNdvi,3)],
    ['Empirical forecast range', interval], ['Held-out mean absolute error', show(stats?.mae,3)]]);
  el('evidence').textContent = prediction ? `Model issued ${report.issuedDate} using observations through ${report.observedThrough}.` :
    'This area and month have too few comparable observations to estimate NDVI.';
  const coverage = real(stats?.intervalCoverage) ? `The band covered ${percent(stats.intervalCoverage)} of ${stats.n} held-out months at this lead time.` : '';
  const benchmark = real(stats?.seasonalMae) ? `Seasonal baseline mean absolute error was ${show(stats.seasonalMae, 3)} on those same months.` : '';
  const observed = area.latestMonth ? `Latest quality-screened observation for this area is ${displayMonth(area.latestMonth)}.` : '';
  detail([observed, coverage, benchmark].filter(Boolean).join(' '));
  const points = [...area.history, ...report.periods.map(month => [month, area.outlook[month]?.ndvi])];
  const values = points.map(([,value]) => value).filter(real);
  if (values.length > 1) trend('Observed NDVI (solid) and outlook (dashed)', points,
    [Math.min(...values) - 0.01, Math.max(...values) + 0.01], area.history.length);
  method(`${report.method} ${report.evaluation} ${report.limits}`,
    [[report.source.name, report.source.doi], ['Quality-screened observations', 'data/vegetation.json']]);
  exportLinks([['Outlook and historical evaluation (JSON)', 'data/ndvi-outlook.json']]);
}

function render() {
  inspectionRequest++;
  if (selectedExport) URL.revokeObjectURL(selectedExport);
  selectedExport = null;
  visibleCandidate = null;
  visibleCandidates = [];
  el('focus-candidate').hidden = true;
  const view = state.view;
  const districtForest = view === 'forest' && data.forest?.base === districtPath;
  const fireCase = districtForest && data.causeCases.find(item => item.id === state.causeCase);
  const a = sequence[el('earlier').selectedIndex];
  const b = sequence[el('later').selectedIndex];
  const forestLayer = el('forest-layer').value;
  const worldcover = view === 'forest' && forestLayer === 'worldcover' && data.worldcover;
  const terrainLayer = view === 'forest' && data.districtTerrain?.layers[forestLayer];
  const recent = view === 'forest' && forestLayer === 'recent' && data.monitor?.districtAvailability;
  const screenedCover = view === 'forest' && forestLayer === 'water-screened' && data.forest?.waterAudit?.baseline_forest_screen;
  const singleForest = worldcover || terrainLayer || recent || screenedCover;
  const compare = Boolean(fireCase || (view !== 'crops' && !singleForest && a && b && !same(a.id, b.id)));
  const hasContext = view === 'forest' && Boolean(data.osmContext && data.forest?.manifest.mode !== 'pilot');
  const showContext = hasContext && el('show-forest-context').checked && data.osmLayers;
  el('heading').textContent = headings[view][0];
  el('description').textContent = headings[view][1];
  el('scope').textContent = view === 'forest' ? (data.forest ? forestScope(data.forest.manifest) : 'Bo‘stonliq district') :
    view === 'radar' ? 'Chimgan–Chorvoq · radar pilot' : 'Uzbekistan';
  if (singleForest) el('scope').textContent = 'Bo‘stonliq district';
  el('map-badge').textContent = view === 'forest' ? 'Forest loss candidates' : view === 'radar' ? 'Sentinel‑1 VV' :
    view === 'vegetation' ? 'Vegetation index · NDVI' : 'Crop screening';
  for (const key of ['map-right', 'split-rule', 'stamp-earlier', 'stamp-later', 'timeline']) el(key).hidden = !compare;
  el('stamp-earlier').textContent = a?.label ?? '';
  el('stamp-later').textContent = b?.label ?? '';
  el('forest-event-field').hidden = !districtForest || !data.causeCases.length;
  const examples = view === 'forest' && compare && !fireCase ? data.forest?.causeEstimates?.examples : null;
  el('cause-examples').hidden = !examples;
  for (const button of el('cause-examples').querySelectorAll('button')) button.disabled = !examples?.[button.dataset.causeExample];
  el('forest-display').hidden = Boolean(fireCase);
  el('crop-controls').hidden = view !== 'crops';
  el('outlook-controls').hidden = view !== 'outlook';
  el('earlier').disabled = el('later').disabled = Boolean(singleForest || sequence.length < 2);
  el('paired-date-fields').hidden = Boolean(singleForest || fireCase);
  el('acquisition-field').hidden = !recent || Boolean(fireCase);
  el('forest-area-field').hidden = view !== 'forest' || data.forestOptions.length < 2;
  el('forest-context-field').hidden = !hasContext;
  el('forest-water-field').hidden = view !== 'forest' || !compare || Boolean(fireCase) || !data.forest?.waterAudit;
  el('delta-field').hidden = true;
  el('trend').hidden = true;
  el('evidence').style.borderLeft = '';
  el('evidence').dataset.state = '';
  drawLegend(view);
  detail('');
  setGeo(maps[1], 'patches');
  for (const map of maps) {
    setGeo(map, 'regions');
    setGeo(map, 'site');
    setGeo(map, 'area', data.country);
    setGeo(map, 'roads', showContext && showContext.roads || null);
    setGeo(map, 'protected', showContext && showContext.protected || null);
  }
  if (fireCase) {
    renderFireCase(fireCase);
    maps[1].resize();
  } else if (view === 'crops') {
    renderCrop();
  } else if (view === 'outlook') {
    renderOutlook();
  } else if (worldcover) {
    renderWorldCover();
  } else if (screenedCover) {
    renderWaterScreenedCover(screenedCover);
  } else if (terrainLayer) {
    renderDistrictTerrain(forestLayer, terrainLayer);
  } else if (recent) {
    renderRecentAcquisitions();
  } else if (compare) {
    ({forest: renderForest, vegetation: renderVegetation, radar: renderRadar})[view](a, b);
    if (el('map-right').hidden === false) maps[1].resize();
  } else {
    setImages(maps[0], []);
    renderMetrics([]);
    exportLinks([]);
    el('evidence').textContent = 'This product needs at least two available observations.';
    method('The dashboard displays the available source data and retains gaps where observations are unavailable.');
  }
  if (showContext) {
    const row = document.createElement('div');
    row.innerHTML = '<span class="candidate-key" style="background:#eab052"></span> Major roads <span class="candidate-key" style="background:#2aab87"></span> Protected boundary';
    el('map-key').append(row);
    const provenance = document.createElement('a');
    provenance.textContent = 'OSM context sources';
    provenance.href = contextPath + 'osm-provenance.json';
    provenance.target = '_blank';
    provenance.rel = 'noopener';
    el('exports').append(provenance);
  }
  updateSplit();
}

function renderFireCase(record) {
  const dateText = value => new Intl.DateTimeFormat('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC'
  }).format(new Date(value));
  el('map-badge').textContent = 'Dated fire evidence';
  el('stamp-earlier').textContent = dateText(record.before.date);
  el('stamp-later').textContent = dateText(record.after.date);
  for (const [side, frame] of [record.before, record.after].entries()) {
    setImages(maps[side], [{ url: casePath + frame.image, corners: corners(...record.bounds) }]);
  }
  el('map-key').innerHTML = '<div>Sentinel‑2 · before and after the incident</div>';
  el('evidence').textContent = 'Agency-reported fire with a same-day NASA FIRMS detection. The model is experimental.';
  renderMetrics([['Event date', dateText(record.date)], ['ΔNBR at review site', record.deltaNbr.toFixed(3)],
    ['FIRMS distance', `${Math.round(record.firms.distance_m)} m`]]);
  inspectionDetails(`${record.name} fire`, [
    ['Coordinates', coordinateLabel([record.longitude, record.latitude])],
    ['Model class', modelCauseLabel(record.prediction) ?? 'Needs review'],
    ['FIRMS detection', dateText(record.firms.date)],
    ['Evidence', 'Agency report, dated Sentinel‑2 and VIIRS']
  ], 'candidate-details');
  exportLinks([['Official incident report', record.source], ['Dated scenes and evidence (JSON)', casePath + 'cases.json']]);
  method('The displayed scenes bracket the incident. The model uses clear observations within 45 days, with a VIIRS detection matched within 10 days and 500 m.', [
    ['NASA FIRMS', 'https://firms.modaps.eosdis.nasa.gov/'], ['Training data', 'https://huggingface.co/datasets/JR-DIGITAL/DISFOR']]);
}

function selectFireCase(id) {
  const record = data.causeCases.find(item => item.id === id);
  state.causeCase = record?.id;
  el('forest-event').value = record?.id || '';
  el('swipe').value = 50;
  render();
  const bounds = record ? [record.bounds.slice(0, 2), record.bounds.slice(2)] : areaBounds;
  maps[0].fitBounds(bounds, { padding: 24, maxZoom: 15, duration: 0 });
}

async function toggleForestContext() {
  const toggle = el('show-forest-context');
  if (toggle.checked && !data.osmLayers) {
    toggle.disabled = true;
    const [roads, protectedAreas] = await Promise.all([
      optional(contextPath + 'roads.geojson'), optional(contextPath + 'protected-areas.geojson')
    ]);
    if (roads?.features && protectedAreas?.features) data.osmLayers = { roads, protected: protectedAreas };
    else toggle.checked = false;
    toggle.disabled = false;
  }
  render();
}

function updateForestLayers(requested) {
  const forestLayers = [['image','True color'],['forest_image','Forest cover']];
  if (data.modelLayers && data.forest?.manifest.mode === 'pilot') forestLayers.push(['model_cover','Tree-cover model score']);
  if (data.worldcover && data.forest?.manifest.mode !== 'pilot') forestLayers.push(['worldcover','ESA reference · 2021']);
  if (data.districtTerrain && data.forest?.manifest.mode !== 'pilot') forestLayers.push(...Object.entries(terrainLabels));
  if (data.monitor?.districtAvailability && data.forest?.manifest.mode !== 'pilot') forestLayers.push(['recent','Recent acquisitions']);
  if (data.forest?.waterAudit?.baseline_forest_screen?.preview) forestLayers.push(['water-screened','2018 cover · water screened']);
  optionSet(el('forest-layer'), forestLayers, requested || el('forest-layer').value);
}

function setView(view, route) {
  state.view = view;
  state.causeCase = undefined;
  state.requestedCandidate = view === 'forest' ? route?.get('candidate') : null;
  el('forest-event').value = '';
  el('show-delta').checked = false;
  for (const tab of document.querySelectorAll('[data-view]')) tab.setAttribute('aria-pressed', String(tab.dataset.view === view));
  if (view === 'crops') cropControls();
  if (view === 'outlook') outlookControls();
  if (view === 'forest') loadCandidates(data.forest);
  const periods = ['annual', 'monthly'].filter(key => data.vegetation?.[key]?.filter(value => value.overlay || value.image).length >= 2);
  if (data.eight?.periods?.length >= 2) periods.push('eight');
  if (!periods.includes(state.period) && periods[0]) state.period = periods[0];
  const periodNames={annual:'Annual comparable season',monthly:'Monthly observation',eight:'8-day observations'};
  optionSet(el('frequency'), periods.map(key => [key, periodNames[key]]), state.period);
  updateForestLayers();
  dateSelect();
  if (route) {
    const requestedLayer = route.get('display');
    if ([...el('forest-layer').options].some(option => option.value === requestedLayer)) el('forest-layer').value = requestedLayer;
    else if (requestedLayer === 'water-screened' && view === 'forest') state.pendingForestLayer = requestedLayer;
    for (const field of ['earlier', 'later']) {
      const value = route.get(field === 'earlier' ? 'before' : 'after');
      if (sequence.some(frame => same(frame.id, value))) el(field).value = value;
    }
    adjustYears();
  }
  areaBounds = view === 'forest' && data.forest ? extentFrom(data.forest.manifest.tiles) :
    view === 'radar' && data.radar ? data.radar.bounds : view === 'crops' ? cropExtent() : countryExtent;
  render();
  maps[0].fitBounds(areaBounds, { padding: 48, duration: 0 });
  if (view === 'forest' && data.forest?.base === districtPath && route?.has('case')) {
    selectFireCase(route.get('case'));
  }
  openRequestedCandidate();
}

function mapClick(event) {
  if (state.view === 'crops' && state.cropLayer === 'activity' && data.cropActivity?.overlay) {
    inspectCropActivity(event.lngLat.toArray());
  } else if (state.view === 'crops' && state.cropLayer !== 'activity') {
    const feature = maps[0].queryRenderedFeatures(event.point, { layers: ['region-fill'] })[0];
    if (feature) {
      const position = event.lngLat.toArray();
      state.region = feature.properties.code;
      state.site = position;
      state.factors = {};
      cropControls();
      render();
    }
  } else if (state.view === 'outlook') {
    const code = maps[0].queryRenderedFeatures(event.point, { layers: ['region-fill'] })[0]?.properties.code;
    if (data.outlook.areas[code]) {
      state.outlookArea = code;
      el('outlook-area').value = code;
      render();
    }
  } else if (state.view === 'vegetation') {
    const feature = maps[0].queryRenderedFeatures(event.point, { layers: ['region-fill'] })[0];
    const left = sequence[el('earlier').selectedIndex];
    const right = sequence[el('later').selectedIndex];
    if (!feature || !left || !right) return;
    const code = feature.properties.code;
    const earlier = left.regions?.find(region => region.code === code);
    const later = right.regions?.find(region => region.code === code);
    detail(`${feature.properties.shapeName} · ${left.label} NDVI ${show(earlier?.meanNdvi,3)} · ${right.label} NDVI ${show(later?.meanNdvi,3)} · Later clear coverage ${percent(later?.coverage)}`);
  } else if (state.view === 'forest' && el('forest-layer').value === 'recent') {
    const scene = maps[0].queryRenderedFeatures(event.point, { layers: ['region-fill'] })[0]?.properties;
    if (scene) detail(`${scene.id} · Scene-wide cloud metadata ${real(scene.cloud) ? `${show(scene.cloud, 1)}%` : 'unavailable'}.`);
  } else if (state.view === 'forest' && visibleCandidates.length) {
    const dividerX = maps[0].getContainer().clientWidth * Number(el('swipe').value) / 100;
    if (event.point.x < dividerX) return;
    const match = maps[1].queryRenderedFeatures(event.point, { layers: ['patch-fill', 'patch-glow'] })[0];
    if (match) {
      const candidate = visibleCandidates.find(feature => same(feature.properties.id, match.properties.id));
      if (candidate) showForestCandidate(candidate.properties, event.lngLat.toArray());
    }
  }
}

function showForestCandidate(properties, position) {
  const { id, year, area, presumed_cause: cause, dnbr_drop: dnbr, slope_deg: slope,
      elevation_m: elevation, aspect_deg: aspect, distance_to_mapped_road_m: roadDistance,
      protected_area: protectedArea, temporal_evidence: evidence } = properties;
  const burned = data.forest.burnEvidence?.candidates?.[id];
  const hotspot = data.forest.firms?.candidates?.[id];
  const water = data.forest.waterAudit?.patches?.[id];
  const estimate = data.forest.causeEstimates?.cases?.[id];
  const modelClass = modelCauseLabel(estimate?.cause);
  const causeClass = modelClass ?? (burned?.state === 'corroborated' ?
    'Possible fire (burn-date evidence; cause still unverified)' : candidateCauseLabel(cause));
  const measuredDnbr = burned?.dnbr?.medianDnbr ?? dnbr;
  const rows = [
    ['Coordinates', coordinateLabel(position)],
    ['Candidate year', year], ['Area', `${area} ha`], [modelClass ? 'Model class' : 'Cause evidence', causeClass],
    ...(estimate?.cause ? [
      ['Sample location', coordinateLabel(estimate.sample)],
      ['Model score', `${percent(estimate.score)} · uncalibrated`],
      ...causeExplanationRows(estimate.explanation),
      ['Sentinel‑2 comparison', estimate.method === 'dated' ?
        `${estimate.evidence.before} → ${estimate.evidence.after} · estimated change window` :
        `Jul–Aug ${estimate.evidence.before} → Jul–Aug ${estimate.evidence.after} · seasonal estimate`],
      ['ΔNBR', show(estimate.deltaNBR, 3)],
      ['ΔNDVI', show(estimate.deltaNDVI, 3)],
      ...(estimate.cause === 'natural_degradation' ?
        [['Specific driver', 'Local weather, pest or field evidence is needed']] : []),
      ...(estimate.method === 'dated' ? [['NASA FIRMS', estimate.firms ?
        `${estimate.firms.date} · ${estimate.firms.distanceM} m from sample` : 'No matched detection in the search window']] : []),
    ] : estimate?.reason ? [['Evidence', estimate.reason]] : []),
    ['Temporal evidence', evidence === '2025 endpoint' ? '2025 endpoint · later observation pending' : evidence],
    [real(water?.both_months_water_fraction_of_candidate) && 'Baseline water',
      real(water?.both_months_water_fraction_of_candidate) && `${percent(water.both_months_water_fraction_of_candidate)} in both July and August 2018`],
    [!estimate?.cause && real(measuredDnbr) && 'ΔNBR', real(measuredDnbr) && measuredDnbr.toFixed(2)],
    [burned?.dates?.length && 'MODIS burn dates', burned?.dates?.slice(0, 3).join(', ')],
    [estimate?.method !== 'dated' && hotspot && 'NASA FIRMS context', hotspot && `${hotspot.observedAt.slice(0,10)} · ${hotspot.inside ? 'detection centre inside candidate' : `${display.format(hotspot.distanceM)} m away`}`],
    [real(elevation) && 'Elevation', real(elevation) && `${display.format(elevation)} m`],
    [real(slope) && 'Slope', real(slope) && `${slope.toFixed(1)}°`],
    [real(aspect) && 'Aspect', real(aspect) && `${Math.round(aspect)}°`],
    [real(roadDistance) && 'Nearest mapped major road', real(roadDistance) && `${display.format(roadDistance)} m`],
    [protectedArea && 'Protected area', protectedArea]
  ].filter(([label, value]) => label && value !== null && value !== undefined && value !== false);
  inspectionDetails(`Candidate ${id}`, rows, 'candidate-details');
}

function causeExplanationRows(terms = []) {
  const names = {
    before_nbr: 'Earlier NBR', after_nbr: 'Later NBR', drop_nbr: 'ΔNBR',
    before_ndmi: 'Earlier NDMI', after_ndmi: 'Later NDMI', drop_ndmi: 'ΔNDMI',
    firms_near_event: 'Nearby VIIRS hotspot'
  };
  return terms.map(([feature, value, points], index) => [
    index === 0 ? 'Why this estimate' : 'Other model input',
    `${names[feature]} ${feature === 'firms_near_event' ? (value ? 'detected' : 'unmatched') : show(value, 3)} · ${points > 0 ? '+' : '−'}${show(Math.abs(points), 1)} score points`
  ]);
}

function openCandidateById(id) {
  const candidate = data.forest?.loss?.features.find(feature => same(feature.properties.id, id));
  if (!candidate) return;
  if (!visibleCandidates.includes(candidate) &&
      !visibleCandidates.some(feature => same(feature.properties.id, id))) {
    state.causeCase = undefined;
    el('forest-event').value = '';
    el('forest-layer').value = 'image';
    el('earlier').value = sequence[0]?.id;
    el('later').value = sequence.at(-1)?.id;
    if (data.forest.waterAudit?.patches?.[id]?.both_months_water_fraction_of_candidate >= .90) {
      el('show-water-candidates').checked = true;
    }
    adjustYears();
    render();
  }
  focusForestCandidate(candidate);
}

function openRequestedCandidate() {
  if (!state.requestedCandidate || !data.forest?.loss) return;
  const id = state.requestedCandidate;
  state.requestedCandidate = null;
  openCandidateById(id);
}

function focusForestCandidate(candidate = visibleCandidate) {
  if (!candidate) return;
  const position = candidateReferencePoint(candidate.geometry);
  const extent = new maplibregl.LngLatBounds();
  const geometry = candidate.geometry;
  const rings = geometry.type === 'Polygon' ? geometry.coordinates : geometry.coordinates.flat();
  for (const ring of rings) for (const point of ring) extent.extend(point);
  el('swipe').value = 25;
  updateSplit();
  if (!extent.isEmpty()) maps[0].fitBounds(extent, { padding: 64, maxZoom: 14.5, duration: 350 });
  if (position) showForestCandidate(candidate.properties, position);
}

let refreshing = false;
async function refreshVisibleData() {
  if (refreshing || document.hidden) return;
  refreshing = true;
  try {
    const view = state.view;
    if (view === 'forest') {
      const study = data.forest;
      const [manifest, monitor, burnIndex, landsat] = await Promise.all([
        study ? optional(`${study.base}manifest.json`, revalidate) : null,
        optional('data/monitor.json', revalidate), optional('data/context/burn-corroboration/latest.json', revalidate),
        study?.base === districtPath ? optional(landsatPath + 'latest.json', revalidate) : null
      ]);
      const monitorChanged = monitor?.monitorCheckedAt && monitor.monitorCheckedAt !== data.monitor?.monitorCheckedAt;
      if (monitorChanged) {
        data.monitor = monitor;
        data.recentAcquisitions = undefined;
      }
      const oldBurn = data.burnDistrictIndex?.summary;
      if (burnIndex) data.burnDistrictIndex = burnIndex;
      const changed = manifest?.generated_at && manifest.generated_at !== study?.manifest.generated_at;
      const landsatChanged = landsat?.districtGeneration && landsat.districtGeneration === study?.manifest.generated_at &&
        (landsat.report !== study.landsat?.report || landsat.supplementReport !== study.landsat?.supplementReport);
      if (landsatChanged) study.landsat = landsat;
      if (study && !study.loading && (changed || (study.base === districtPath && burnIndex?.summary !== oldBurn &&
          burnIndex?.districtGeneration === study.manifest.generated_at))) {
        if (changed) study.manifest = manifest;
        study.loss = null;
        study.hansen = null;
        study.burnEvidence = null;
        study.waterAudit = null;
        study.protectedSummary = null;
        study.firms = null;
        study.landsat = null;
        if (state.view === view && data.forest === study) loadCandidates(study);
      } else if (study?.base === districtPath && !study.loading && (!study.waterAudit || !study.protectedSummary || !study.firms)) {
        const [water, protectedSummary, firms] = await Promise.all([
          study.waterAudit ? null : optional(waterAuditPath, revalidate),
          study.protectedSummary ? null : optional(protectedSummaryPath, revalidate),
          study.firms ? null : optional(firmsPath + 'latest.json', revalidate)
        ]);
        if (water?.generated_from === study.manifest.generated_at) study.waterAudit = water;
        if (protectedSummary?.districtGeneration === study.manifest.generated_at) study.protectedSummary = protectedSummary;
        if (firms?.districtGeneration === study.manifest.generated_at) study.firms = firms;
        const contextChanged = (water && water === study.waterAudit) || (protectedSummary && protectedSummary === study.protectedSummary) ||
          (firms && firms === study.firms);
        if ((contextChanged || monitorChanged || landsatChanged) && state.view === view && data.forest === study) {
          updateForestLayers(state.pendingForestLayer);
          if (el('forest-layer').value === state.pendingForestLayer) state.pendingForestLayer = null;
          render();
        }
      } else if ((monitorChanged || landsatChanged) && state.view === view) render();
    } else if (view === 'crops') {
      const activity = await optional(activityPath, revalidate);
      if (activity?.overlay && activity.checkedAt !== data.cropActivity?.checkedAt) {
        const added = !data.cropActivity;
        data.cropActivity = activity;
        if (state.view === 'crops') {
          if (added) cropControls();
          if (state.cropLayer === 'activity') render();
        }
      }
    } else if (view === 'vegetation' || view === 'outlook') {
      const marker = await optional('data/vegetation-refresh.json', revalidate);
      if (marker?.checkedAt && marker.checkedAt !== data.vegetationRefresh?.checkedAt) {
        const [vegetation, outlook, eight] = await Promise.all([
          optional('data/vegetation.json', revalidate), optional('data/ndvi-outlook.json', revalidate),
          marker.eightDay ? optional('data/vegetation-eight.json', revalidate) : null
        ]);
        if (vegetation?.monthly) data.vegetation = vegetation;
        if (eight?.periods?.length) data.eight = eight;
        if (outlook?.periods?.length) {
          data.outlook = outlook;
          document.querySelector('[data-view="outlook"]').hidden = false;
        }
        data.vegetationRefresh = marker;
        if (state.view === 'vegetation') {
          dateSelect(true);
          adjustYears();
          render();
        } else if (state.view === 'outlook') {
          outlookControls();
          render();
        }
      }
    }
  } finally {
    refreshing = false;
  }
}

async function start() {
  const [
    forestOptions, country, boundaries, vegetation, crops, radar, model, modelLayers, terrain, hansen,
    worldcover, burn, monitor, eight, districtTerrain, osmContext, holdout, burnDistrictIndex, cropZones, cropClimate, orchardRegister, outlook,
    vegetationRefresh, cropIndex, retraining, cropProduction, districtModelHoldout, cropActivity, landClasses, causeCases
  ] = await Promise.all([
    forestData(), optional('data/country.geojson'), optional('data/boundaries.json'), optional('data/vegetation.json'),
    optional('data/crops.json'), optional('data/radar.json'), optional('data/model-report.json'),
    optional('data/model-layers.json'), optional('data/terrain.json'), optional('data/forest/hansen-agreement.json'),
    optional('data/forest/worldcover-preview.json'), optional('data/forest/burn-evidence.json'), optional('data/monitor.json'),
    optional('data/vegetation-eight.json'), optional(contextPath + 'terrain.json'), optional(contextPath + 'osm-provenance.json'),
    optional('data/model-holdout-audit.json'), optional('data/context/burn-corroboration/latest.json'),
    optional('data/crop-zones/manifest.json'), optional('data/crop-climate/manifest.json'),
    optional('data/crop-climate/orchard-register.json'), optional('data/ndvi-outlook.json'), optional('data/vegetation-refresh.json'),
    optional('data/crop-zones/site-index/manifest.json'), optional('data/model-transfer-audit.json'), optional('data/crop-production.json'),
    optional('data/model-district-holdout.json'), optional(activityPath, revalidate), optional(landClassesPath),
    optional(casePath + 'cases.json', revalidate)
  ]);
  const route = new URLSearchParams(location.search);
  const requested = { district: districtPath, pilot: pilotPath }[route.get('area')];
  const forest = forestOptions.find(item => item.base === requested) || forestOptions[0];
  data = { forest, forestOptions, country, boundaries, vegetation, crops, radar, model, modelLayers, terrain,
    hansen, worldcover, burn, monitor, eight, districtTerrain, osmContext, holdout, burnDistrictIndex, cropZones, cropClimate, orchardRegister,
    outlook, vegetationRefresh, retraining, cropProduction, districtModelHoldout, cropActivity, landClasses,
    causeCases: Array.isArray(causeCases) ? causeCases : [],
    cropIndex: cropIndex && String(cropIndex.cropIds) === String(Object.keys(cropZones?.crops || {})) ? cropIndex : null };
  document.querySelector('[data-view="outlook"]').hidden = !outlook?.periods?.length;
  optionSet(el('forest-area'), forestOptions.map(item => [item.base, forestScope(item.manifest)]), forest?.base);
  optionSet(el('forest-event'), [['', 'Annual forest map'], ...data.causeCases.map(item =>
    [item.id, `${item.name} · ${item.date}`])], '');
  const options = { style: mapStyle, center: [64.5, 41.1], zoom: 5, maxZoom: 17 };
  maps = [new maplibregl.Map({ ...options, container: 'map' }),
    new maplibregl.Map({ ...options, container: 'map-right', interactive: false, attributionControl: false })];
  maps[0].addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
  maps[0].on('move', () => maps[1].jumpTo({ center: maps[0].getCenter(), zoom: maps[0].getZoom(),
    bearing: maps[0].getBearing(), pitch: maps[0].getPitch() }));
  await Promise.all(maps.map(map => new Promise(resolve => map.once('style.load', resolve))));
  for (const map of maps) ownLayers(map);
  addLossLayers(maps[1]);
  for (const tab of document.querySelectorAll('[data-view]')) tab.addEventListener('click', () => setView(tab.dataset.view));
  for (const id of ['earlier','later']) el(id).addEventListener('change', () => { adjustYears(); render(); });
  el('forest-layer').addEventListener('change', () => { state.pendingForestLayer = null; render(); });
  el('forest-event').addEventListener('change', event => selectFireCase(event.target.value));
  el('show-forest-context').addEventListener('change', toggleForestContext);
  el('show-water-candidates').addEventListener('change', render);
  el('forest-area').addEventListener('change', () => {
    state.pendingForestLayer = null;
    data.forest = forestOptions.find(item => item.base === el('forest-area').value);
    setView('forest');
  });
  el('show-delta').addEventListener('change', render);
  el('outlook-month').addEventListener('change', event => { state.outlookMonth = event.target.value; render(); });
  el('outlook-area').addEventListener('change', event => { state.outlookArea = event.target.value; render(); });
  el('acquisition-date').addEventListener('change', event => { state.acquisitionDate = event.target.value; render(); });
  el('focus-candidate').addEventListener('click', () => focusForestCandidate());
  for (const button of el('cause-examples').querySelectorAll('button')) {
    button.addEventListener('click', () => openCandidateById(data.forest?.causeEstimates?.examples?.[button.dataset.causeExample]));
  }
  el('frequency').addEventListener('change', () => { state.period = el('frequency').value; dateSelect(); render(); });
  el('swipe').addEventListener('input', updateSplit);
  connectSplitHandle();
  el('reset-map').addEventListener('click', () => {
    if (state.causeCase) selectFireCase(state.causeCase);
    else maps[0].fitBounds(areaBounds, { padding: 48, duration: 250 });
  });
  maps[0].on('click', mapClick);
  document.addEventListener('visibilitychange', refreshVisibleData);
  setInterval(refreshVisibleData, 120000);
  const initial = route.get('view');
  const requestedCrop = route.get('crop');
  if (cropCatalog().has(requestedCrop)) state.crop = requestedCrop;
  const requestedRegion = route.get('region');
  if (data.crops?.regions[requestedRegion]) state.region = requestedRegion;
  if (initial === 'crops' && route.has('site')) {
    const coordinates = route.get('site').split(',').map(value => value.trim() ? Number(value) : NaN);
    if (coordinates.length === 2 && coordinates.every((value, index) =>
      Number.isFinite(value) && value >= countryExtent[0][index] && value <= countryExtent[1][index])) {
      state.site = coordinates;
    }
  }
  state.cropLayer = route.get('layer') || state.cropLayer;
  for (const [key, parameter] of [['water','maxwater'],['output','minoutput']]) {
    const value = Number(route.get(parameter));
    if (route.has(parameter) && real(value) && value >= 0) state.cropBudget[key] = value;
  }
  const defaultView = vegetation?.annual?.filter(item => item.overlay || item.image).length >= 2 ? 'vegetation' : 'forest';
  const requestedView = Object.hasOwn(headings, initial) && (initial !== 'outlook' || outlook?.periods?.length);
  setView(requestedView ? initial : defaultView, route);
}

start().catch(error => {
  el('evidence').textContent = 'The map could not be initialized. Check that the browser supports WebGL and reload.';
  el('evidence').dataset.state = 'error';
  console.error(error);
});
