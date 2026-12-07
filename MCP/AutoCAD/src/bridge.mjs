import { mkdir, readdir } from 'node:fs/promises';
import net from 'node:net';
import path from 'node:path';
import { setTimeout as wait } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const pipeDirectory = '\\\\.\\pipe\\';
const pipePrefix = 'CadAgentHub.AutoCAD.v1.';
const maxBytes = 1024 * 1024;
const defaultOutput = fileURLToPath(new URL('../outputs/', import.meta.url));

export class BridgeError extends Error {
  constructor(code, message, details) {
    super(message);
    this.code = code;
    this.details = details;
  }
}

function requireWindows() {
  if (process.platform !== 'win32') {
    throw new BridgeError('WINDOWS_REQUIRED', 'The AutoCAD bridge requires Windows.');
  }
}

export async function listInstances() {
  requireWindows();
  const entries = await readdir(pipeDirectory);
  return entries
    .filter((entry) => entry.startsWith(pipePrefix))
    .map((entry) => entry.slice(pipePrefix.length))
    .filter((suffix) => /^[1-9][0-9]*$/.test(suffix))
    .map(Number)
    .sort((a, b) => a - b);
}

async function targetPid(pid) {
  if (pid !== undefined) return pid;
  const instances = await listInstances();
  if (instances.length !== 1) {
    throw new BridgeError(
      instances.length ? 'AMBIGUOUS_INSTANCE' : 'BRIDGE_NOT_FOUND',
      instances.length
        ? 'Multiple AutoCAD bridges are available. Specify pid.'
        : 'Load the AutoCAD.Agent.dll for your AutoCAD release with NETLOAD and run CADAGENTSTATUS.',
      { pids: instances },
    );
  }
  return instances[0];
}

function exchange(pipe, message) {
  return new Promise((resolve, reject) => {
    const socket = net.createConnection(pipe);
    let sent = false;
    let size = 0;
    const chunks = [];
    const finish = (error, response) => {
      socket.destroy();
      if (error) reject(error);
      else resolve(response);
    };
    socket.setTimeout(45_000, () => {
      finish(new BridgeError('BRIDGE_TIMEOUT', 'No response from AutoCAD. Inspect the drawing before retrying a write.'));
    });
    socket.once('connect', () => {
      sent = true;
      socket.write(message);
    });
    socket.once('error', (error) => {
      const unavailable = !sent && ['ENOENT', 'EBUSY', 'EAGAIN'].includes(error.code);
      finish(new BridgeError(
        unavailable ? 'PIPE_UNAVAILABLE' : 'TRANSPORT_ERROR',
        sent ? 'Connection lost after dispatch. Inspect the drawing before retrying a write.' : error.message,
      ));
    });
    socket.once('end', () => {
      finish(new BridgeError('INCOMPLETE_RESPONSE', 'AutoCAD closed the pipe before completing its response.'));
    });
    socket.on('data', (chunk) => {
      const newline = chunk.indexOf(10);
      const part = newline === -1 ? chunk : chunk.subarray(0, newline);
      size += part.length;
      if (size > maxBytes) {
        finish(new BridgeError('RESPONSE_TOO_LARGE', 'The AutoCAD bridge response exceeded 1 MiB.'));
        return;
      }
      chunks.push(part);
      if (newline === -1) return;
      let response;
      try {
        response = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      } catch {
        finish(new BridgeError('INVALID_RESPONSE', 'The AutoCAD bridge returned invalid JSON.'));
        return;
      }
      if (response?.ok === true && response.result && typeof response.result === 'object') {
        finish(null, response.result);
      } else {
        finish(new BridgeError(response?.error?.code ?? 'INVALID_RESPONSE',
          response?.error?.message ?? 'The AutoCAD bridge returned an unrecognized response.'));
      }
    });
  });
}

export async function callBridge(method, { pid, ...args } = {}) {
  requireWindows();
  const selected = await targetPid(pid);
  const pipe = `${pipeDirectory}${pipePrefix}${selected}`;
  const message = JSON.stringify({ method, args }) + '\n';
  if (Buffer.byteLength(message) > maxBytes) {
    throw new BridgeError('REQUEST_TOO_LARGE', 'The AutoCAD bridge request exceeded 1 MiB.');
  }
  const deadline = Date.now() + 2_000;
  for (;;) {
    try {
      return await exchange(pipe, message);
    } catch (error) {
      if (error.code !== 'PIPE_UNAVAILABLE') throw error;
      if (Date.now() >= deadline) {
        throw new BridgeError('PIPE_UNAVAILABLE', `The AutoCAD bridge for PID ${selected} is not available.`);
      }
      await wait(100);
    }
  }
}

export async function outputPath(filename) {
  if (!/^[^<>:"/\\|?*\u0000-\u001f]+\.dwg$/iu.test(filename)
      || /^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/iu.test(filename)
      || filename.startsWith(' ') || filename.startsWith('.')) {
    throw new BridgeError('INVALID_FILENAME', 'Provide a local .dwg filename with no directory components.');
  }
  const root = process.env.AUTOCAD_MCP_OUTPUT_DIR || defaultOutput;
  if (!/^[A-Z]:[\\/]/i.test(root)) {
    throw new BridgeError('INVALID_OUTPUT_DIR', 'AUTOCAD_MCP_OUTPUT_DIR must be an absolute local drive path.');
  }
  await mkdir(root, { recursive: true });
  return path.win32.join(root, filename);
}
