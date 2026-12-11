// Load a delivered model folder with the real Cubism Core and report what is in the moc3.
// usage: node core_check.mjs <path to live2dcubismcore.min.js> <model folder>
import fs from 'node:fs';
import path from 'node:path';
import { loadModel } from './core_load.mjs';

const [corePath, folder] = process.argv.slice(2);
let loaded;
try { loaded = await loadModel(corePath, folder); } catch (e) { console.log(JSON.stringify({ ok: false, error: String(e.message || e) })); process.exit(1); }
const { Core, model, model3, modelFile } = loaded;
const refs = model3.FileReferences;
const missing = [];
const need = [refs.Moc, ...(refs.Textures || []), refs.Physics, refs.DisplayInfo, refs.UserData, refs.Pose,
  ...(refs.Expressions || []).map((e) => e.File),
  ...Object.values(refs.Motions || {}).flat().map((m) => m.File)].filter(Boolean);
for (const f of need) if (!fs.existsSync(path.join(folder, f))) missing.push(f);
const p = model.parameters;
const ids = Array.from(p.ids);
const params = ids.map((id, i) => ({ id, min: p.minimumValues[i], max: p.maximumValues[i], def: p.defaultValues[i] }));
const paramSet = new Set(ids);

const physics = refs.Physics ? JSON.parse(fs.readFileSync(path.join(folder, refs.Physics), 'utf8')) : null;
const physMissing = [];
if (physics) for (const g of physics.PhysicsSettings) {
  for (const i of g.Input) if (!paramSet.has(i.Source.Id)) physMissing.push(i.Source.Id);
  for (const o of g.Output) if (!paramSet.has(o.Destination.Id)) physMissing.push(o.Destination.Id);
}
const expMissing = {};
for (const e of refs.Expressions || []) {
  const j = JSON.parse(fs.readFileSync(path.join(folder, e.File), 'utf8'));
  const bad = (j.Parameters || []).map((x) => x.Id).filter((id) => !paramSet.has(id));
  if (bad.length) expMissing[e.Name] = bad;
}
const groupMissing = (model3.Groups || []).flatMap((g) => g.Ids.filter((id) => !paramSet.has(id)));
const vtubeFile = fs.readdirSync(folder).find((f) => f.endsWith('.vtube.json'));
let vtube = null;
if (vtubeFile) {
  const v = JSON.parse(fs.readFileSync(path.join(folder, vtubeFile), 'utf8'));
  vtube = {
    model: v.FileReferences?.Model,
    mapped: (v.ParameterSettings || []).map((s) => `${s.Input}->${s.OutputLive2D}`),
    unmappedOutputs: (v.ParameterSettings || []).map((s) => s.OutputLive2D).filter((id) => id && !paramSet.has(id)),
    hotkeys: (v.Hotkeys || []).length,
  };
}
// Does moving a parameter actually move vertices? (the model is alive, not a static picture)
const d = model.drawables;
const snapshot = () => Array.from({ length: d.count }, (_, i) => Float32Array.from(d.vertexPositions[i]));
const moved = (a, b) => a.reduce((n, v, i) => n + (v.some((x, k) => Math.abs(x - b[i][k]) > 1e-5) ? 1 : 0), 0);
model.update();
const rest = snapshot();
const probe = {};
for (const id of ['ParamAngleX', 'ParamAngleY', 'ParamAngleZ', 'ParamEyeLOpen', 'ParamEyeBallX', 'ParamMouthOpenY', 'ParamMouthForm', 'ParamBrowLY', 'ParamBodyAngleX', 'ParamBreath']) {
  const i = ids.indexOf(id);
  if (i < 0) { probe[id] = 'absent'; continue; }
  const keep = p.values[i];
  p.values[i] = id.includes('Open') && p.defaultValues[i] > 0.5 ? p.minimumValues[i] : p.maximumValues[i];
  model.update();
  probe[id] = moved(rest, snapshot());
  p.values[i] = keep;
}
console.log(JSON.stringify({
  ok: true, model3: modelFile, coreVersion: Core.Version ? Core.Version.csmGetVersion() : null,
  canvas: model.canvasinfo ? { w: model.canvasinfo.CanvasWidth, h: model.canvasinfo.CanvasHeight, ppu: model.canvasinfo.PixelsPerUnit } : null,
  parameters: ids.length, parts: model.parts.count, drawables: d.count,
  longestId: Math.max(...ids.map((s) => s.length)), missingFiles: missing, physicsGroups: physics ? physics.PhysicsSettings.length : 0,
  physicsIdsNotInModel: [...new Set(physMissing)], expressionIdsNotInModel: expMissing, groupIdsNotInModel: groupMissing,
  vtube, drawablesMovedByParameter: probe,
}, null, 1));
