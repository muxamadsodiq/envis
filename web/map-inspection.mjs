const landCover = new Map([
  [10, 'Tree cover'], [20, 'Shrubland'], [30, 'Grassland'], [40, 'Cropland'],
  [50, 'Built-up'], [60, 'Bare or sparse vegetation'], [70, 'Snow and ice'],
  [80, 'Permanent water'], [90, 'Herbaceous wetland'], [95, 'Mangroves'], [100, 'Moss and lichen']
]);

export function landCoverLabel(code) { return landCover.get(code) ?? null; }

export function coordinateLabel([longitude, latitude]) {
  return `${Math.abs(latitude).toFixed(5)}° ${latitude < 0 ? 'S' : 'N'}, ${Math.abs(longitude).toFixed(5)}° ${longitude < 0 ? 'W' : 'E'}`;
}

function mercatorY(latitude) {
  return Math.log(Math.tan(Math.PI / 4 + latitude * Math.PI / 360));
}

export function imagePixel([longitude, latitude], [west, south, east, north], width, height) {
  if (![longitude, latitude].every(Number.isFinite) || longitude < west || longitude > east || latitude < south || latitude > north) return null;
  const x = (longitude - west) / (east - west);
  const top = mercatorY(north);
  const y = (top - mercatorY(latitude)) / (top - mercatorY(south));
  return [Math.min(width - 1, Math.max(0, Math.floor(x * width))), Math.min(height - 1, Math.max(0, Math.floor(y * height)))];
}

export function activityAtPixel(pixel, classes) {
  if (!pixel || pixel[3] === 0) return null;
  const color = '#' + Array.from(pixel.slice(0, 3), channel => channel.toString(16).padStart(2, '0')).join('');
  return classes.find(item => item.color.toLowerCase() === color) ?? null;
}

const images = new Map();
export async function readMapPixel(url, bounds, coordinates) {
  if (!imagePixel(coordinates, bounds, 1, 1)) return null;
  if (!images.has(url)) {
    const image = new Image();
    image.src = url;
    images.set(url, image.decode().then(() => image).catch(error => { images.delete(url); throw error; }));
  }
  const image = await images.get(url);
  const [x, y] = imagePixel(coordinates, bounds, image.naturalWidth, image.naturalHeight);
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const context = canvas.getContext('2d');
  context.imageSmoothingEnabled = false;
  context.drawImage(image, x, y, 1, 1, 0, 0, 1, 1);
  return context.getImageData(0, 0, 1, 1).data;
}
