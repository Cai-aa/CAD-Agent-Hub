import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { pathToFileURL } from 'node:url';
import { z } from 'zod';
import { BridgeError, callBridge, listInstances, outputPath } from './bridge.mjs';

const pid = z.number().int().positive().max(2_147_483_647).optional();
const drawing = {
  pid,
  drawing_id: z.string().regex(/^[0-9a-f]{32}$/).describe('Drawing identifier from autocad_status.'),
};
const point = z.tuple([z.number().finite(), z.number().finite()])
  .describe('[x, y] in drawing units on the WCS XY plane.');
const entity = z.discriminatedUnion('type', [
  z.object({ type: z.literal('line'), layer: layerName(), start: point, end: point }).strict(),
  z.object({ type: z.literal('circle'), layer: layerName(), center: point, radius: z.number().finite().positive() }).strict(),
  z.object({
    type: z.literal('polyline'), layer: layerName(), vertices: z.array(point).min(2).max(128),
    closed: z.boolean().optional(),
  }).strict(),
  z.object({
    type: z.literal('aligned_dimension'), layer: layerName(), start: point, end: point, dimension_line: point,
  }).strict(),
]);

function layerName() {
  return z.string().trim().min(1).max(255).optional().describe('Layer name. A missing layer is created when drawing.');
}

function result(value, isError = false) {
  return {
    ...(isError ? { isError: true } : {}),
    content: [{ type: 'text', text: JSON.stringify(value) }],
    structuredContent: value,
  };
}

function action(handler) {
  return async (args) => {
    try {
      return result(await handler(args));
    } catch (error) {
      return result({
        code: error instanceof BridgeError ? error.code : 'SERVER_ERROR',
        message: error.message ?? String(error),
        ...(error.details ? { details: error.details } : {}),
      }, true);
    }
  };
}

export function createServer({ call = callBridge, instances = listInstances, makePath = outputPath } = {}) {
  const server = new McpServer({ name: 'cad-agent-hub-autocad', version: '0.1.0' });
  const readOnly = { readOnlyHint: true, idempotentHint: true, openWorldHint: false };
  const addOnly = { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false };

  server.registerTool('autocad_instances', {
    description: 'List local AutoCAD PIDs with the CAD Agent Hub plugin loaded.',
    inputSchema: {},
    annotations: readOnly,
  }, action(async () => ({ pids: await instances() })));

  server.registerTool('autocad_status', {
    description: 'Read the active drawing identity, insertion units and write access. Use its PID and drawing_id for subsequent calls.',
    inputSchema: { pid },
    annotations: readOnly,
  }, action((args) => call('status', args)));

  server.registerTool('autocad_inspect', {
    description: 'Read ModelSpace entities and their native geometry/measurements. Query by handle, or page through entities with an optional layer filter. Include layer names on request.',
    inputSchema: z.object({
      ...drawing,
      handles: z.array(z.string().regex(/^[0-9a-f]{1,16}$/i)).min(1).max(100).optional(),
      layer: z.string().trim().min(1).max(255).optional(),
      offset: z.number().int().nonnegative().max(2_147_483_647).optional(),
      limit: z.number().int().min(1).max(100).optional(),
      include_layers: z.boolean().optional(),
    }).strict(),
    annotations: readOnly,
  }, action((args) => {
    if (args.handles && [args.layer, args.offset, args.limit].some((value) => value !== undefined)) {
      throw new BridgeError('INVALID_ARGUMENT', 'Query by handles or use layer and pagination arguments.');
    }
    return call('inspect', args);
  }));

  server.registerTool('autocad_draw', {
    description: 'Add native ModelSpace line, circle, polyline and aligned dimension entities in one transaction. Use drawing units and WCS XY. Returns handles for autocad_inspect. The drawing stays open for review.',
    inputSchema: z.object({ ...drawing, entities: z.array(entity).min(1).max(50) }).strict(),
    annotations: addOnly,
  }, action((args) => call('draw', args)));

  server.registerTool('autocad_save_copy', {
    description: 'Save the current drawing as a separate DWG in the configured local output folder. Provide a filename only. Existing files are protected from overwrite.',
    inputSchema: z.object({ ...drawing, filename: z.string().min(5).max(120) }).strict(),
    annotations: { ...addOnly, idempotentHint: true },
  }, action(async ({ filename, ...args }) => call('save_copy', { ...args, path: await makePath(filename) })));

  return server;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await createServer().connect(new StdioServerTransport());
}
