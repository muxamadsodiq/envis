import assert from 'node:assert/strict';
import test from 'node:test';
import { activityAtPixel, coordinateLabel, imagePixel, landCoverLabel } from '../web/map-inspection.mjs';

test('reported coordinates use latitude first and preserve hemisphere', () => {
  assert.equal(coordinateLabel([-69.218, 41.2995]), '41.29950° N, 69.21800° W');
  assert.equal(coordinateLabel([69.218, -41.2995]), '41.29950° S, 69.21800° E');
});

test('image sampling uses the same Mercator rows as the overlay', () => {
  const bounds = [69, 40, 71, 45];
  assert.deepEqual(imagePixel([70, 42.5], bounds, 100, 100), [50, 51]);
  assert.equal(imagePixel([72, 42.5], bounds, 100, 100), null);
  assert.equal(imagePixel([70, 46], bounds, 100, 100), null);
});

test('activity keeps a transparent pixel distinct from a gray observation gap', () => {
  const classes = [{color:'#8a98a5', label:'Insufficient clear observations'}];
  assert.equal(activityAtPixel([138, 152, 165, 255], classes), classes[0]);
  assert.equal(activityAtPixel([138, 152, 165, 0], classes), null);
  assert.equal(activityAtPixel([190, 190, 190, 255], classes), null);
});

test('land-cover classes keep cropland, grassland and built-up distinct', () => {
  assert.equal(landCoverLabel(40), 'Cropland');
  assert.equal(landCoverLabel(30), 'Grassland');
  assert.equal(landCoverLabel(50), 'Built-up');
  assert.equal(landCoverLabel(0), null);
});
