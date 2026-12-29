import { createServer } from 'node:http';

/**
 * 通用的会话桥 HTTP 壳（宿主无关）。
 * 只做路由、body 解析与错误包装；具体怎么驱动会话由适配层通过 handlers 注入：
 * handlers = { health?, turn(body), spawn(body), prune(body), rebuild(body) }
 */
export function createTurnServer(options) {
  const { port, host = '127.0.0.1', handlers, log = () => {} } = options;

  function readBody(request) {
    return new Promise((resolve, reject) => {
      let raw = '';
      request.on('data', (chunk) => { raw += chunk; });
      request.on('end', () => {
        try {
          resolve(raw ? JSON.parse(raw) : {});
        } catch (error) {
          reject(error);
        }
      });
      request.on('error', reject);
    });
  }

  function send(response, status, payload) {
    const body = JSON.stringify(payload);
    response.writeHead(status, { 'content-type': 'application/json', 'content-length': Buffer.byteLength(body) });
    response.end(body);
  }

  const server = createServer(async (request, response) => {
    try {
      if (request.method === 'GET' && request.url === '/health') {
        send(response, 200, handlers.health ? await handlers.health() : { ok: true, service: 'life-bridge' });
        return;
      }
      if (request.method === 'POST' && request.url === '/prune') {
        const body = await readBody(request);
        send(response, 200, handlers.prune ? await handlers.prune(body) : { ok: true });
        return;
      }
      if (request.method === 'POST' && request.url === '/turn') {
        send(response, 200, await handlers.turn(await readBody(request)));
        return;
      }
      if (request.method === 'POST' && request.url === '/spawn') {
        send(response, 200, await handlers.spawn(await readBody(request)));
        return;
      }
      if (request.method === 'POST' && (request.url === '/rebuild-channel' || request.url === '/compact-channel')) {
        send(response, 200, await handlers.rebuild(await readBody(request)));
        return;
      }
      send(response, 404, { ok: false, error: 'not found' });
    } catch (error) {
      log('request failed: ' + String(error && error.message ? error.message : error));
      send(response, 500, { ok: false, error: String(error && error.message ? error.message : error) });
    }
  });

  server.listen(port, host);
  return {
    server,
    close() {
      return new Promise((resolve) => server.close(() => resolve()));
    }
  };
}
