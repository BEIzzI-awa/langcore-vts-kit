// Shared loader: start the Cubism Core in Node and open the moc3 of a model folder.
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { createRequire } from 'node:module';

export async function loadModel(corePath, folder) {
  if (!globalThis.__core) {
    // The Core's loader takes the Node path when it sees `process`, and expects CommonJS globals.
    globalThis.__dirname = path.dirname(path.resolve(corePath));
    globalThis.__filename = path.resolve(corePath);
    globalThis.require = createRequire(import.meta.url);
    vm.runInThisContext(fs.readFileSync(corePath, 'utf8') + '\nglobalThis.__core = Live2DCubismCore;');
    await new Promise((resolve) => setTimeout(resolve, 1500)); // the Core prepares its wasm asynchronously
  }
  const Core = globalThis.__core;
  const modelFile = fs.readdirSync(folder).find((f) => f.endsWith('.model3.json'));
  const model3 = JSON.parse(fs.readFileSync(path.join(folder, modelFile), 'utf8'));
  const buf = fs.readFileSync(path.join(folder, model3.FileReferences.Moc));
  const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  const moc = Core.Moc.fromArrayBuffer(ab);
  if (!moc) throw new Error('Core refused the moc3');
  const model = Core.Model.fromMoc(moc);
  return { Core, model, model3, modelFile };
}
