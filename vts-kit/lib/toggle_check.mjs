// Check layers that a parameter shows and hides, in the exported moc3:
// - the layer's opacity must follow only its own parameter, whatever every other parameter does;
// - with an anchor layer given, the layer must stay on the anchor when the head turns.
// usage: node toggle_check.mjs <core js> <model folder> <checks.json>
//   checks.json: [{ "mesh": "...", "toggle": "Param...", "anchor": "..." | null }, ...]
// prints one JSON array with a result per check.
import fs from 'node:fs';
import path from 'node:path';
import { loadModel } from './core_load.mjs';

const [corePath, folder, checksFile] = process.argv.slice(2);
const checks = JSON.parse(fs.readFileSync(checksFile, 'utf8'));
const { model, model3 } = await loadModel(corePath, folder);
const p = model.parameters;
const d = model.drawables;
const ids = Array.from(p.ids);
const drawIds = Array.from(d.ids);

// parameters that physics writes are not inputs: leave them out of the sweep
const physicsOut = new Set();
if (model3.FileReferences.Physics) {
  const physics = JSON.parse(fs.readFileSync(path.join(folder, model3.FileReferences.Physics), 'utf8'));
  for (const g of physics.PhysicsSettings) for (const o of g.Output) physicsOut.add(o.Destination.Id);
}
const set = (pose) => {
  for (let i = 0; i < ids.length; i++) p.values[i] = pose[ids[i]] ?? p.defaultValues[i];
  model.update();
};
const centre = (i) => {
  const v = d.vertexPositions[i];
  let x = 0, y = 0;
  for (let k = 0; k < v.length; k += 2) { x += v[k]; y += v[k + 1]; }
  return [x / (v.length / 2), y / (v.length / 2)];
};
const heads = ['ParamAngleX', 'ParamAngleY', 'ParamAngleZ'].filter((id) => ids.includes(id));
const range = (id) => { const i = ids.indexOf(id); return [p.minimumValues[i], p.maximumValues[i]]; };

const results = [];
for (const check of checks) {
  const mesh = drawIds.indexOf(check.mesh);
  const anchor = check.anchor ? drawIds.indexOf(check.anchor) : -1;
  if (mesh < 0 || !ids.includes(check.toggle)) {
    results.push({ ...check, error: mesh < 0 ? 'mesh not in the model' : 'toggle parameter not in the model' });
    continue;
  }
  const others = ids.filter((id) => id !== check.toggle && !physicsOut.has(id));
  let worst = { err: 0 };
  let posesChecked = 0;
  const test = (pose, label) => {
    for (const t of [0, 0.5, 1]) {
      set({ ...pose, [check.toggle]: t });
      const err = Math.abs(d.opacities[mesh] - t);
      posesChecked++;
      if (err > worst.err) worst = { err: +err.toFixed(4), at: label, toggle: t, opacity: +d.opacities[mesh].toFixed(4) };
    }
  };
  // every other parameter alone at min and max, and combined with each head angle
  for (const id of others) {
    for (const v of range(id)) {
      test({ [id]: v }, `${id}=${v}`);
      for (const head of heads) {
        if (head === id) continue;
        for (const hv of range(head)) test({ [id]: v, [head]: hv }, `${id}=${v} ${head}=${hv}`);
      }
    }
  }
  const result = { ...check, posesChecked, worstOpacityError: worst };
  if (anchor >= 0 && heads.length === 3) {
    set({ [check.toggle]: 1 });
    const rest = [centre(mesh), centre(anchor)];
    let drift = 0, driftAt = '';
    const [[x0, x1], [y0, y1], [, z1]] = heads.map(range);
    for (const [ax, ay, az] of [[x0, 0, 0], [x1, 0, 0], [0, y0, 0], [0, y1, 0], [0, 0, z1], [x1 * 0.66, y1, 0], [x0 * 0.66, y0, -z1]]) {
      set({ [check.toggle]: 1, ParamAngleX: ax, ParamAngleY: ay, ParamAngleZ: az });
      const m = centre(mesh), a = centre(anchor);
      const dist = Math.hypot((m[0] - a[0]) - (rest[0][0] - rest[1][0]), (m[1] - a[1]) - (rest[0][1] - rest[1][1]));
      if (dist > drift) { drift = dist; driftAt = `${ax},${ay},${az}`; }
    }
    result.maxDriftFromAnchorInCanvasPixels = +(drift * model.canvasinfo.PixelsPerUnit).toFixed(2);
    result.driftAt = driftAt;
  }
  results.push(result);
}
console.log(JSON.stringify(results, null, 1));
