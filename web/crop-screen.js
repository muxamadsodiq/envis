const FACTORS = ['climate', 'soil', 'water', 'terrain'];
const KNOWN_ANSWERS = ['yes', 'conditional', 'no'];

export function evaluateCropScreen(scenario) {
  const answers = FACTORS.map(factor => scenario?.[factor]);

  if (answers.includes('no')) return 'unsuitable';
  if (answers.some(answer => !KNOWN_ANSWERS.includes(answer))) return 'unknown';
  if (answers.includes('conditional')) return 'conditional';
  return 'suitable';
}

export function estimateIrrigation({ eto, kc, rainfall, hectares, efficiency }) {
  if (![eto,kc,rainfall,hectares,efficiency].every(Number.isFinite) ||
      eto < 0 || kc <= 0 || rainfall < 0 || hectares <= 0 || efficiency <= 0 || efficiency > 1) return null;
  const cropMm = eto * kc;
  const netMm = Math.max(0, cropMm - rainfall);
  return { cropMm, netMm, grossCubicMetres: netMm * hectares * 10 / efficiency };
}

export function locateCropCell(grid, position) {
  if (!grid || !position) return null;
  const [west, south, east, north] = grid.bounds;
  const [lon, lat] = position;
  if (lon < west || lon >= east || lat <= south || lat > north) return null;
  const column = Math.floor((lon - west) / (east - west) * grid.width);
  const row = Math.floor((north - lat) / (north - south) * grid.height);
  return {row, column};
}

export function sampleCropGrid(grid, values, position) {
  const cell = locateCropCell(grid, position);
  if (!cell || !Array.isArray(values)) return null;
  const value = values[cell.row * grid.width + cell.column];
  return Number.isFinite(value) ? value : null;
}

export const cropBudgetClasses = [
  { label: 'Meets both targets', color: '#21864a' },
  { label: 'Above water limit', color: '#dfac41' },
  { label: 'Below output target or unsuitable', color: '#b84a3c' }
];

export function cropBudgetClass(suitability, water, output, waterLimit, outputTarget) {
  if (![suitability, water, output, waterLimit, outputTarget].every(Number.isFinite) ||
      suitability < 1 || suitability > 8 || water < 0 || output < 0) return null;
  if (suitability === 8 || output < outputTarget) return 2;
  return water > waterLimit ? 1 : 0;
}
