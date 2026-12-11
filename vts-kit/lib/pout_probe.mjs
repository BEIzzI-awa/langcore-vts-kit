// Read-only drawable probe. Usage: node pout_probe.mjs CORE EXPORT REQUEST_JSON OUTPUT_JSON
// UVs are raw Core UVs (v increases upwards); vertices are canvas pixels (x right, y down).
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { loadModel } from './core_load.mjs';

function check(ok, why) { if (!ok) throw new Error(why); }
const object = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const count = (v, min, max) => Number.isSafeInteger(v) && v >= min && v <= max;
const finite = Number.isFinite;

function regular(file, max) {
  const stat = fs.statSync(file);
  check(stat.isFile() && count(stat.size, 1, max), `missing, empty or oversized file: ${file}`);
  return file;
}

// Resolve export references as files inside the export, including after symlink resolution.
function reference(root, name, max) {
  check(typeof name === 'string' && name.length && !/[:\x00-\x1f]/.test(name) &&
    !/^[\\/]/.test(name) && !name.split(/[\\/]/).includes('..'), 'unsafe model reference');
  const file = fs.realpathSync(path.join(root, name));
  const relative = path.relative(root, file);
  check(relative && !path.isAbsolute(relative) && relative !== '..' && !relative.startsWith(`..${path.sep}`),
    'model reference outside export');
  return regular(file, max);
}

function validateRequest(request) {
  check(object(request) && typeof request.mesh === 'string' && request.mesh.length > 0 &&
    request.mesh.length <= 128 && Array.isArray(request.poses) && count(request.poses.length, 1, 512), 'invalid mesh or pose list');
  for (const pose of request.poses) {
    check(object(pose) && Object.keys(pose).length <= 64 && Object.values(pose).every(finite), 'invalid pose');
  }
}

// No rasterization or editing here: preserve source index order in every returned array.
export function sampleDrawable(model, model3, request) {
  validateRequest(request);
  const d = model.drawables, p = model.parameters, ppu = model.canvasinfo.PixelsPerUnit;
  check(finite(ppu) && ppu > 0 && count(d.count, 1, 8192) && d.ids.length === d.count, 'invalid canvas or drawable count');
  const ids = Array.from(d.ids);
  check(new Set(ids).size === ids.length, 'duplicate drawable IDs');
  const i = ids.indexOf(request.mesh);
  check(i !== -1, 'drawable not found');
  check(!model.offscreens || model.offscreens.count === 0, 'offscreen rendering is unsupported');
  // Core constant flags: normal blend is 0, with optional double-sided bit (1 << 2).
  // Additive/multiply (bits 0/1), inverted-mask and unknown bits are refused.
  const flags = d.constantFlags[i], blend = d.blendModes == null ? null : d.blendModes[i];
  check((flags === 0 || flags === 4) && (d.blendModes == null || blend === 0), 'unsupported material or inverted mask');
  check(d.maskCounts.length === d.count && d.maskCounts[i] === 0, 'drawable is clipped');
  let maskEntries = 0;
  for (let j = 0; j < d.count; j++) {
    const n = d.maskCounts[j];
    check(count(n, 0, d.count) && (maskEntries += n) <= 65536, 'invalid or oversized mask table');
    if (!n) continue;
    const masks = d.masks[j];
    check(masks?.length === n && !masks.includes(i), 'invalid mask table or drawable used as mask');
  }

  const vertexCount = d.vertexCounts[i], indexCount = d.indexCounts[i];
  check(count(vertexCount, 3, 4096) && count(indexCount, 3, 24576) && indexCount % 3 === 0 &&
    vertexCount * request.poses.length <= 262144, 'invalid or oversized mesh/pose product');
  const sourceUv = d.vertexUvs[i], indices = d.indices[i];
  check(sourceUv?.length === 2 * vertexCount && indices?.length === indexCount, 'missing or misaligned UV/indices');
  const uv = Array.from({ length: vertexCount }, (_, k) => {
    const u = sourceUv[k * 2], v = sourceUv[k * 2 + 1];
    check(finite(u) && finite(v) && u >= 0 && u <= 1 && v >= 0 && v <= 1, 'invalid or out-of-atlas UV');
    return [u, v];
  });
  const triangles = [];
  for (let k = 0; k < indexCount; k += 3) {
    const tri = [indices[k], indices[k + 1], indices[k + 2]];
    check(tri.every(j => count(j, 0, vertexCount - 1)) && new Set(tri).size === 3, 'invalid triangle');
    triangles.push(tri);
  }
  const textures = model3.FileReferences.Textures, textureIndex = d.textureIndices[i];
  check(Array.isArray(textures) && count(textureIndex, 0, textures.length - 1) &&
    typeof textures[textureIndex] === 'string', 'unsupported texture reference');
  const params = Array.from(p.ids);
  const paramIndex = new Map(params.map((name, k) => [name, k]));
  check(count(params.length, 0, 4096) && paramIndex.size === params.length &&
    [p.values, p.minimumValues, p.maximumValues, p.defaultValues].every(a => a.length === params.length), 'invalid parameter table');
  for (let k = 0; k < params.length; k++) {
    const lo = p.minimumValues[k], hi = p.maximumValues[k], def = p.defaultValues[k];
    check([lo, hi, def].every(finite) && lo <= def && def <= hi, 'invalid parameter range/default');
  }
  const poses = request.poses.map(pose => {
    // Start from defaults every time; omitted parameters must not carry over from another sample.
    p.values.set(p.defaultValues);
    for (const [name, value] of Object.entries(pose)) {
      const k = paramIndex.get(name);
      check(k !== undefined && value >= p.minimumValues[k] && value <= p.maximumValues[k], `unknown or out-of-range parameter: ${name}`);
      p.values[k] = value;
    }
    model.update();
    const xy = d.vertexPositions[i], opacity = d.opacities[i];
    check(xy?.length === vertexCount * 2 && finite(opacity) && opacity >= 0 && opacity <= 1, 'invalid posed geometry or opacity');
    const vertices = Array.from({ length: vertexCount }, (_, k) => {
      const x = xy[2 * k] * ppu, y = -xy[2 * k + 1] * ppu;
      check(finite(x) && finite(y), 'non-finite canvas position');
      return [x, y];
    });
    return { vertices, opacity };
  });
  return { uv, triangles, texture: textures[textureIndex], poses, invariants: {
    mesh: request.mesh, drawableIndex: i, vertexCount, indexCount, textureIndex, constantFlags: flags,
    blendMode: blend, maskCount: 0, pixelsPerUnit: ppu,
  } };
}

async function main(args) {
  check(args.length === 4, 'usage: node pout_probe.mjs CORE EXPORT REQUEST_JSON OUTPUT_JSON');
  const [core, folder, input, output] = args;
  const request = JSON.parse(fs.readFileSync(regular(input, 1024 * 1024), 'utf8'));
  validateRequest(request);
  const root = fs.realpathSync(folder);
  const files = fs.readdirSync(root).filter(f => f.endsWith('.model3.json'));
  check(files.length === 1, 'expected exactly one model3.json');
  const metadata = JSON.parse(fs.readFileSync(reference(root, files[0], 4 * 1024 * 1024), 'utf8'));
  reference(root, metadata.FileReferences.Moc, 128 * 1024 * 1024);
  const { model, model3, modelFile } = await loadModel(core, root);
  const sampled = sampleDrawable(model, model3, request);
  const texture = reference(root, sampled.texture, 128 * 1024 * 1024);
  const hash = createHash('sha256');
  for await (const chunk of fs.createReadStream(texture)) hash.update(chunk);
  Object.assign(sampled.invariants, { modelFile, texture: sampled.texture, textureSha256: hash.digest('hex') });
  // No partial result from an invalid sample and no overwritten source model or prior probe.
  fs.writeFileSync(output, JSON.stringify(sampled), { flag: 'wx' });
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main(process.argv.slice(2)).catch(err => { console.error(`pout probe: ${err.message}`); process.exitCode = 1; });
}
