// A small Node WebSocket server that sends SS01 packets to the viewer. Send-only: it answers ping and close
// and ignores everything else. It binds loopback, checks the Host header and refuses a foreign Origin, the
// same rules as the Python frame server. Use SSH forwarding for a remote viewer.
import { createHash } from "node:crypto";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import type { Duplex } from "node:stream";

const GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
const LOOPBACK_HOST = /^(?:localhost\.?|127(?:\.\d{1,3}){3}|\[::1\])(?::(\d{1,5}))?$/i;
const LOOPBACK_ORIGIN = /^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?$/i;
const HOSTED_VIEWERS = ["https://maxmil45.github.io"];

export type ServeOptions = {
  frames: Iterable<Uint8Array> | AsyncIterable<Uint8Array>;
  port?: number;
  hz?: number;
  metadata?: Record<string, unknown>;
  allowOrigins?: readonly string[];
};

export function binaryFrame(payload: Uint8Array) {
  const n = payload.length;
  const head = n < 126 ? Buffer.from([0x82, n]) : n < 65536 ? Buffer.from([0x82, 126, n >> 8, n & 255]) : Buffer.alloc(10);
  if (n >= 65536) {
    head[0] = 0x82;
    head[1] = 127;
    head.writeBigUInt64BE(BigInt(n), 2);
  }
  return Buffer.concat([head, payload]);
}

function hostAllowed(request: IncomingMessage) {
  const host = request.headers.host;
  const match = host === undefined ? null : LOOPBACK_HOST.exec(host);
  return !!match && (match[1] === undefined || (+match[1] >= 1 && +match[1] <= 65535));
}

export async function serveFrames({ frames, port = 8765, hz = 20, metadata = {}, allowOrigins = [] }: ServeOptions) {
  const allowed = new Set([...HOSTED_VIEWERS, ...allowOrigins]);
  const clients = new Set<Duplex>();
  let started = false;
  const pace = async () => {
    const period = 1000 / hz;
    let due = performance.now();
    for await (const frame of frames) {
      await new Promise((r) => setTimeout(r, Math.max(0, due - performance.now())));
      if (stopped) return;
      const message = binaryFrame(frame);
      for (const c of clients) c.write(message);
      due = Math.max(due + period, performance.now());
    }
  };
  let stopped = false;
  const server = createServer((request, response) => {
    const origin = request.headers.origin;
    const forbidden = !hostAllowed(request) ? "Host" : origin && !LOOPBACK_ORIGIN.test(origin) && !allowed.has(origin) ? "Origin" : "";
    if (forbidden) {
      response.writeHead(403).end(`${forbidden} not allowed`);
    } else if (request.url === "/metadata") {
      response.writeHead(200, { "content-type": "application/json", ...(origin ? { "access-control-allow-origin": origin } : {}) });
      response.end(JSON.stringify(metadata));
    } else response.writeHead(404).end();
  });
  server.on("upgrade", (request: IncomingMessage, socket: Duplex) => {
    const origin = request.headers.origin;
    const key = request.headers["sec-websocket-key"];
    if (!hostAllowed(request) || (origin && !LOOPBACK_ORIGIN.test(origin) && !allowed.has(origin)) || typeof key !== "string") {
      socket.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
      return;
    }
    const accept = createHash("sha1").update(key + GUID).digest("base64");
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
    clients.add(socket);
    socket.on("close", () => clients.delete(socket));
    socket.on("error", () => clients.delete(socket));
    socket.on("data", (chunk: Buffer) => {
      // Only the first byte (opcode) and length matter: answer ping, finish on close, ignore the rest.
      const opcode = chunk[0] & 15;
      if (opcode === 8) socket.end(Buffer.from([0x88, 0]));
      else if (opcode === 9) socket.write(Buffer.from([0x8a, 0]));
    });
    if (!started) {
      started = true;
      void pace().then(() => {
        for (const c of clients) c.end(Buffer.from([0x88, 0]));
      });
    }
  });
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", resolve);
  });
  const bound = (server.address() as AddressInfo).port;
  return {
    url: `ws://127.0.0.1:${bound}/`,
    port: bound,
    close: () =>
      new Promise<void>((resolve) => {
        stopped = true;
        for (const c of clients) c.destroy();
        server.close(() => resolve());
      }),
  };
}
