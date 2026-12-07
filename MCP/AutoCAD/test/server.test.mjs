import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js';
import { BridgeError, outputPath } from '../src/bridge.mjs';
import { createServer } from '../src/server.mjs';

const drawing = { pid: 1234, drawing_id: 'a'.repeat(32) };

async function connect(t, implementation) {
  const server = createServer(implementation);
  const client = new Client({ name: 'autocad-test', version: '1.0.0' });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  await server.connect(serverTransport);
  await client.connect(clientTransport);
  t.after(async () => {
    await client.close();
    await server.close();
  });
  return client;
}

test('MCP publishes its drawing contract and forwards target identity', async (t) => {
  const calls = [];
  const client = await connect(t, {
    instances: async () => [1234],
    call: async (method, args) => {
      calls.push({ method, args });
      return { created: [{ handle: '4A' }] };
    },
  });
  const { tools } = await client.listTools();
  assert.deepEqual(tools.map(({ name }) => name), [
    'autocad_instances', 'autocad_status', 'autocad_inspect', 'autocad_draw', 'autocad_save_copy',
  ]);
  const assertSchemaItemsAreNotArrays = (node, path = '') => {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) {
      node.forEach((entry, index) => assertSchemaItemsAreNotArrays(entry, `${path}/${index}`));
      return;
    }
    if ('items' in node) {
      assert.equal(Array.isArray(node.items), false, `Draft-07 tuple array items at ${path}/items is rejected by Draft 2020-12 / DeepSeek APIs`);
    }
    for (const [key, value] of Object.entries(node)) {
      assertSchemaItemsAreNotArrays(value, `${path}/${key}`);
    }
  };
  for (const tool of tools) {
    assertSchemaItemsAreNotArrays(tool.inputSchema, tool.name);
  }
  assert.equal(tools[2].annotations.readOnlyHint, true);
  assert.equal(tools[3].annotations.readOnlyHint, false);
  const found = await client.callTool({ name: 'autocad_instances' });
  assert.deepEqual(found.structuredContent, { pids: [1234] });

  const args = { ...drawing, entities: [{ type: 'circle', center: [5, 8], radius: 4, layer: 'HOLES' }] };
  const result = await client.callTool({ name: 'autocad_draw', arguments: args });
  assert.deepEqual(result.structuredContent, { created: [{ handle: '4A' }] });
  assert.deepEqual(calls, [{ method: 'draw', args }]);
});

test('invalid or ambiguous input does not reach AutoCAD', async (t) => {
  let dispatched = false;
  const client = await connect(t, { call: async () => { dispatched = true; return {}; } });
  const invalidDraw = await client.callTool({
    name: 'autocad_draw',
    arguments: { ...drawing, entities: [{ type: 'circle', center: [0, 0], radius: -1 }] },
  });
  assert.equal(invalidDraw.isError, true);
  const invalidInspect = await client.callTool({
    name: 'autocad_inspect', arguments: { ...drawing, handles: ['F8'], layer: 'HOLES' },
  });
  assert.equal(invalidInspect.structuredContent.code, 'INVALID_ARGUMENT');
  assert.equal(dispatched, false);
});

test('save resolves the output locally and preserves native error codes', async (t) => {
  const client = await connect(t, {
    makePath: async (filename) => `C:/drawings/${filename}`,
    call: async (method, args) => {
      assert.equal(method, 'save_copy');
      assert.deepEqual(args, { ...drawing, path: 'C:/drawings/安装板.dwg' });
      throw new BridgeError('FILE_EXISTS', 'Drawing already exists.');
    },
  });
  const result = await client.callTool({
    name: 'autocad_save_copy', arguments: { ...drawing, filename: '安装板.dwg' },
  });
  assert.equal(result.isError, true);
  assert.equal(result.structuredContent.code, 'FILE_EXISTS');
  for (const name of ['../out.dwg', 'A:out.dwg', 'dir\\out.dwg', 'CON.test.dwg', 'out.dxf']) {
    await assert.rejects(outputPath(name), { code: 'INVALID_FILENAME' });
  }
});
