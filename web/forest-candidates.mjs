function insideRing([x, y], ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

function polygonArea(ring) {
  let area = 0;
  for (let i = 0; i < ring.length - 1; i++) {
    area += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1];
  }
  return Math.abs(area) / 2;
}

function representativePoint(rings) {
  const exterior = rings[0] || [];
  if (exterior.length < 4) return exterior[0] || [0, 0];
  const ys = [...new Set(exterior.map(point => point[1]))].sort((a, b) => a - b);
  let best = null;
  for (let i = 0; i < ys.length - 1; i++) {
    const y = (ys[i] + ys[i + 1]) / 2;
    const intersections = [];
    for (let j = 0; j < exterior.length - 1; j++) {
      const [x1, y1] = exterior[j];
      const [x2, y2] = exterior[j + 1];
      if ((y1 <= y && y < y2) || (y2 <= y && y < y1)) {
        intersections.push(x1 + (y - y1) * (x2 - x1) / (y2 - y1));
      }
    }
    intersections.sort((a, b) => a - b);
    for (let j = 0; j + 1 < intersections.length; j += 2) {
      const width = intersections[j + 1] - intersections[j];
      const point = [(intersections[j] + intersections[j + 1]) / 2, y];
      if (width > 0 && insideRing(point, exterior) && !rings.slice(1).some(ring => insideRing(point, ring)) &&
          (!best || width > best.width)) best = { point, width };
    }
  }
  return best?.point || exterior[0];
}

export function candidateReferencePoint(geometry) {
  const polygons = geometry?.type === 'Polygon' ? [geometry.coordinates] :
    geometry?.type === 'MultiPolygon' ? geometry.coordinates : [];
  if (!polygons.length) return null;
  const largest = polygons.reduce((best, next) => polygonArea(next[0] || []) > polygonArea(best[0] || []) ? next : best);
  return representativePoint(largest);
}

export function candidateCauseLabel(cause) {
  const labels = {
    possible_fire: 'Possible fire (unverified)',
    possible_logging: 'Possible logging (unverified)',
    possible_degradation: 'Possible degradation (unverified)'
  };
  return labels[cause] || 'Cause under review';
}

const MODEL_CAUSE_LABELS = new Map([
  ['fire', 'Fire'], ['logging', 'Logging'], ['natural_degradation', 'Natural disturbance']
]);

export function modelCauseLabel(cause) {
  return MODEL_CAUSE_LABELS.get(cause);
}
