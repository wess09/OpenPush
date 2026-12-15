import { providers, send } from 'openpush';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';

const kinds = providers();
assert.equal(Object.keys(kinds).length, 19);
assert.equal(Object.values(kinds).filter(x => x === 'conditional_rich').length, 4);
assert.equal(Object.values(kinds).filter(x => x === 'text').length, 2);
const requests = [];
const server = createServer(async (request, response) => {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  requests.push({ path: request.url, headers: request.headers, raw: Buffer.concat(chunks).toString() });
  switch (request.url) {
    case '/gotify/message': return response.end('{"id":31}');
    case '/ntfy': return response.end('{"id":"abc"}');
    case '/push': return response.end('{"code":200}');
    case '/custom': return response.end('OK');
    case '/redirect': response.writeHead(307, { Location: '/wrong' }); return response.end();
    case '/large': return response.end('{"id":"abc"}' + ' '.repeat(1024 * 1024));
    case '/rejected': return response.end('{"error":"fixture-secret"}');
    default: response.writeHead(400); response.end();
  }
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
try {
  const base = 'http://127.0.0.1:' + server.address().port;
  const token = 'fixture-secret';
  const notice = { title: 'Ready', text: 'Review', images: ['https://cdn.example/a(1).png'] };
  const gotify = { provider: 'gotify', url: base + '/gotify', token };
  const ntfy = { provider: 'ntfy', url: base + '/ntfy', token, topic: 'reports', priority: 'high' };
  assert.equal((await send(gotify, notice)).messageId, '31');
  assert.equal(requests[0].headers['x-gotify-key'], token);
  assert.equal(JSON.parse(requests[0].raw).message, 'Review\n\n![image](https://cdn.example/a%281%29.png)');
  assert.equal((await send(ntfy, notice)).messageId, 'abc');
  assert.equal(requests[1].headers.authorization, 'Bearer ' + token);
  assert.equal(JSON.parse(requests[1].raw).priority, 4);
  await send({ provider: 'bark', baseUrl: base, deviceKey: 'device' }, notice);
  assert.equal(JSON.parse(requests[2].raw).image, notice.images[0]);
  const custom = { provider: 'custom', url: base + '/custom', data: { message: 'New: $' + '{content}' } };
  await send(custom, { text: 'Hi $&' });
  assert.equal(JSON.parse(requests[3].raw).message, 'New: Hi $&');
  await assert.rejects(send(custom, notice), TypeError);
  await assert.rejects(send({ ...custom, headers: { Host: 'wrong' } }, { text: 'Hi' }), TypeError);
  await assert.rejects(send({ ...ntfy, url: 'http://ntfy.example' }, notice), TypeError);
  assert.equal(requests.length, 4);
  for (const path of ['/redirect', '/large', '/rejected']) {
    await assert.rejects(send({ ...ntfy, url: base + path }, notice), e => !e.message.includes(token));
  }
  assert.equal(requests.length, 7);
  assert.ok(!requests.some(r => r.path === '/wrong'));
  console.log('PASS: local Gotify, ntfy, Bark, custom requests, no redirect/retry, 1 MiB reply limit');
} finally {
  server.closeAllConnections();
  server.close();
}
