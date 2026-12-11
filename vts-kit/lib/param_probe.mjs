// List every parameter of a model with its range and what it visibly does:
// how many drawables move or change opacity at min and at max, and which ones.
// usage: node param_probe.mjs <core js> <model folder> [out.json]
import fs from 'node:fs';
import { loadModel } from './core_load.mjs';

const [corePath, folder, outFile] = process.argv.slice(2);
const { model } = await loadModel(corePath, folder);
const p = model.parameters;
const d = model.drawables;
const ids = Array.from(p.ids);
const drawIds = Array.from(d.ids);

const snapshot = () => ({
  pos: Array.from({ length: d.count }, (_, i) => Float32Array.from(d.vertexPositions[i])),
  op: Float32Array.from(d.opacities),
});
const diff = (a, b) => {
  const moved = [];
  const faded = [];
  for (let i = 0; i < d.count; i++) {
    let max = 0;
    for (let k = 0; k < a.pos[i].length; k++) max = Math.max(max, Math.abs(a.pos[i][k] - b.pos[i][k]));
    if (max > 1e-5) moved.push(drawIds[i]);
    if (Math.abs(a.op[i] - b.op[i]) > 1e-4) faded.push(`${drawIds[i]}:${a.op[i].toFixed(2)}>${b.op[i].toFixed(2)}`);
  }
  return { moved, faded };
};

model.update();
const rest = snapshot();
const rows = ids.map((id, i) => {
  const row = { id, min: p.minimumValues[i], max: p.maximumValues[i], def: p.defaultValues[i] };
  for (const [key, value] of [['atMin', row.min], ['atMax', row.max]]) {
    const keep = p.values[i];
    p.values[i] = value;
    model.update();
    row[key] = diff(rest, snapshot());
    p.values[i] = keep;
  }
  model.update();
  return row;
});
if (outFile) fs.writeFileSync(outFile, JSON.stringify(rows, null, 1));
for (const r of rows) {
  const short = (x) => `${x.moved.length} moved, ${x.faded.length} faded`;
  console.log(`${r.id.padEnd(26)} ${String(r.min).padStart(5)}..${String(r.max).padEnd(5)} def ${String(r.def).padEnd(5)} | min: ${short(r.atMin)} | max: ${short(r.atMax)}`);
}
