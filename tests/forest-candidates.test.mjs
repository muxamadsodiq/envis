import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

import { candidateCauseLabel, candidateReferencePoint, modelCauseLabel } from '../web/forest-candidates.mjs';

function pointInRing([x, y], ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

function pointInPolygon(point, rings) {
  return pointInRing(point, rings[0]) && !rings.slice(1).some(ring => pointInRing(point, ring));
}

test('focus coordinates for a concave polygon lie inside the candidate', () => {
  const candidate = {
    type: 'Feature',
    properties: { id: 'BOS-1', presumed_cause: 'unknown' },
    geometry: { type: 'Polygon', coordinates: [[[0, 0], [4, 0], [4, 1], [1, 1], [1, 4], [0, 4], [0, 0]]] }
  };

  assert.ok(pointInPolygon(candidateReferencePoint(candidate.geometry), candidate.geometry.coordinates));
});

test('focus coordinates for a MultiPolygon use the largest polygon', () => {
  const candidate = {
    type: 'Feature',
    properties: { id: 'BOS-2' },
    geometry: { type: 'MultiPolygon', coordinates: [
      [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
      [[[3, 3], [5, 3], [5, 5], [3, 5], [3, 3]]]
    ] }
  };

  assert.ok(pointInPolygon(candidateReferencePoint(candidate.geometry), candidate.geometry.coordinates[1]));
});

test('candidates without evidence are awaiting cause review', () => {
  assert.equal(candidateCauseLabel('unknown'), 'Cause under review');
  assert.equal(candidateCauseLabel(null), 'Cause under review');
});

test('possible causes remain explicitly unverified', () => {
  assert.equal(candidateCauseLabel('possible_fire'), 'Possible fire (unverified)');
  assert.equal(candidateCauseLabel('possible_logging'), 'Possible logging (unverified)');
  assert.equal(candidateCauseLabel('possible_degradation'), 'Possible degradation (unverified)');
});

test('model predictions display their class names', () => {
  assert.equal(modelCauseLabel('fire'), 'Fire');
  assert.equal(modelCauseLabel('logging'), 'Logging');
  assert.equal(modelCauseLabel('natural_degradation'), 'Natural disturbance');
  assert.equal(modelCauseLabel(null), undefined);
});

test('Radar is absent from the checkpoint product navigation', async () => {
  const html = await readFile(new URL('../web/index.html', import.meta.url), 'utf8');
  assert.doesNotMatch(html, /<button\b[^>]*data-view="radar"/);
});
