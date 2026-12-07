import assert from 'node:assert/strict';
import { stat } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';

const pid = Number(process.argv[2]);
assert(Number.isSafeInteger(pid) && pid > 0, 'Supply the PID of a disposable AutoCAD session with a blank drawing.');
const filename = process.argv[3] ?? `four-hole-plate-${Date.now()}.dwg`;
const expectedSeries = process.argv[4];
const client = new Client({ name: 'autocad-live-test', version: '1.0.0' });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [fileURLToPath(new URL('../src/server.mjs', import.meta.url))],
  env: process.env.AUTOCAD_MCP_OUTPUT_DIR
    ? { AUTOCAD_MCP_OUTPUT_DIR: process.env.AUTOCAD_MCP_OUTPUT_DIR }
    : {},
});

async function invoke(name, args, expectedError) {
  const result = await client.callTool({ name: `autocad_${name}`, arguments: args ?? {} });
  const value = result.structuredContent ?? result.content;
  if (expectedError) {
    assert.equal(result.isError, true, JSON.stringify(value));
    assert.equal(value.code, expectedError, JSON.stringify(value));
  } else {
    assert(!result.isError, JSON.stringify(value));
  }
  return value;
}

try {
  await client.connect(transport);
  const { tools } = await client.listTools();
  assert.equal(tools.length, 5);
  const { pids } = await invoke('instances');
  assert(pids.includes(pid), `No bridge for PID ${pid}. Found ${pids.join(', ')}.`);
  const initial = await invoke('status', { pid });
  assert.equal(initial.pid, pid);
  const series = /^R?((?:23\.[01]|24\.[0-3]|25\.[01]|26\.0))(?!\d)/.exec(initial.acadver)?.[1];
  assert(series, `Unexpected AutoCAD release: ${initial.acadver}`);
  if (expectedSeries) assert.equal(series, expectedSeries);
  assert(initial.document, 'Open a blank metric drawing first.');
  assert.equal(initial.document.insunits, 4, 'The test drawing must use millimeters.');
  assert.equal(initial.document.read_only, false);
  const target = { pid, drawing_id: initial.document.drawing_id };
  const blank = await invoke('inspect', { ...target, include_layers: true });
  assert.equal(blank.total, 0, 'The drawing must be empty.');

  const line = { type: 'line', layer: 'MCP_ROLLBACK', start: [0, 0], end: [10, 0] };
  await invoke('draw', { ...target, drawing_id: '0'.repeat(32), entities: [line] }, 'DRAWING_CHANGED');
  await invoke('draw', { ...target, entities: [line, { ...line, end: line.start }] }, 'INVALID_ARGUMENT');
  const rolledBack = await invoke('inspect', { ...target, include_layers: true });
  assert.equal(rolledBack.total, 0);
  assert.deepEqual(rolledBack.layers, blank.layers, 'Layer creation must also roll back.');

  const centers = [[15, 15], [105, 15], [105, 65], [15, 65]];
  const made = await invoke('draw', {
    ...target,
    entities: [
      { type: 'polyline', layer: 'OUTLINE', vertices: [[0, 0], [120, 0], [120, 80], [0, 80]], closed: true },
      ...centers.map((center) => ({ type: 'circle', layer: 'HOLES', center, radius: 5 })),
      { type: 'aligned_dimension', layer: 'DIM', start: [0, 0], end: [120, 0], dimension_line: [0, -12] },
      { type: 'aligned_dimension', layer: 'DIM', start: [120, 0], end: [120, 80], dimension_line: [132, 0] },
    ],
  });
  assert.equal(made.created.length, 7);
  const handles = made.created.map(({ handle }) => handle);
  assert.equal(new Set(handles).size, 7);
  const inspected = await invoke('inspect', { ...target, handles, include_layers: true });
  assert.deepEqual(inspected.missing_handles, []);
  assert.deepEqual(inspected.entities.map(({ handle }) => handle), handles);
  const [outline, ...detail] = inspected.entities;
  assert.equal(outline.layer, 'OUTLINE');
  assert.equal(outline.geometry.closed, true);
  assert.equal(outline.geometry.area, 9600);
  assert.equal(outline.geometry.length, 400);
  assert.deepEqual(outline.geometry.vertices.map(({ point }) => point), [[0, 0, 0], [120, 0, 0], [120, 80, 0], [0, 80, 0]]);
  for (const [index, center] of centers.entries()) {
    assert.equal(detail[index].layer, 'HOLES');
    assert.deepEqual(detail[index].geometry.center, [...center, 0]);
    assert.equal(detail[index].geometry.diameter, 10);
  }
  const measurements = detail.slice(4).map(({ geometry }) => geometry.measurement);
  assert(Math.abs(measurements[0] - 120) < 1e-8 && Math.abs(measurements[1] - 80) < 1e-8,
    `Unexpected aligned dimension measurements: ${measurements.join(', ')}`);
  const holes = await invoke('inspect', { ...target, layer: 'HOLES', limit: 2 });
  assert.equal(holes.total, 4);
  assert.equal(holes.next_offset, 2);
  const next = await invoke('inspect', { ...target, layer: 'HOLES', offset: holes.next_offset, limit: 2 });
  assert.deepEqual(next.entities.map(({ handle }) => handle), handles.slice(3, 5));

  const saved = await invoke('save_copy', { ...target, filename });
  const file = await stat(saved.path);
  assert.equal(saved.bytes, file.size);
  assert(saved.bytes > 0);
  await invoke('save_copy', { ...target, filename }, 'FILE_EXISTS');
  assert.deepEqual(await invoke('status', { pid }), initial);
  console.log(JSON.stringify({
    verified: true, pid, drawing_id: target.drawing_id, outline_mm: [120, 80],
    holes: centers.map((center_mm) => ({ center_mm, diameter_mm: 10 })),
    dimensions_mm: measurements, handles, rollback: true, overwrite_protected: true,
    saved: saved.path, bytes: saved.bytes,
  }, null, 2));
} finally {
  await client.close();
}
