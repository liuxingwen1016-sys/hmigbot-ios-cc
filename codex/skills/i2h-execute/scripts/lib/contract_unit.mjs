// Actual target-module observations. Source expectations are compared in Python.
// The binding adapter receives no expected values and returns no trusted verdict.
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { stripTypeScriptTypes } from 'node:module';
const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const data = text => 'data:text/javascript;base64,' + Buffer.from(text).toString('base64');
const modulePath = path.join(job.root, job.module);
// Bounded, dependency-free business modules; the real compiler handles ArkTS UI.
const product = /\.(ets|ts)$/.test(modulePath)
  ? await import(data(stripTypeScriptTypes(fs.readFileSync(modulePath, 'utf8'), { mode: 'transform' })))
  : await import(pathToFileURL(modulePath).href);
const adapter = await import(pathToFileURL(path.join(job.root, job.adapter)).href);
const observations = [];
for (const scenario of job.scenarios) {
  let state = await adapter.initial(product);
  for (const step of scenario.steps) {
    state = await adapter.dispatch(product, state, step.action, step.value ?? '');
    observations.push({ scenario: scenario.id, step: step.id, observed: await adapter.observe(state) });
  }
}
process.stdout.write(JSON.stringify(observations));
