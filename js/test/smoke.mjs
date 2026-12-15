// No non-loopback requests.
import { send } from 'openpush';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';

assert.equal(createRequire(import.meta.url)('openpush').send, send);
const seen = [];
let mode = 'ok';
const server = createServer(async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const body = Buffer.concat(chunks).toString();
  seen.push({ path: req.url, method: req.method, headers: req.headers, body: JSON.parse(body) });
  res.setHeader('Content-Type', 'application/json');
  if (mode === 'redirect' && req.url !== '/wrong') {
    res.writeHead(307, { Location: '/wrong' });
    res.end();
  } else if (mode === 'rejected') {
    res.end(JSON.stringify({ status: 'failed', retcode: 100, wording: 'fixture-token' }));
  } else if (mode === 'invalid') {
    res.end('{"status":"ok","retcode":0}');
  } else {
    res.end(JSON.stringify({ status: 'ok', retcode: 0, data: { message_id: -42 } }));
  }
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
try {
  const endpoint = 'http://127.0.0.1:' + server.address().port;
  const group = { provider: 'onebotv11', endpoint, accessToken: 'fixture-token', groupId: 123456n };
  const privateChat = { provider: 'onebotv11', endpoint: endpoint + '/v11/', userId: '654321' };
  const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';
  const message = { title: 'Ready', text: '页面已完成', images: [png, Buffer.from(png, 'base64')] };
  const receipt = await send(group, message);
  assert.deepEqual(receipt, { provider: 'onebotv11', state: 'accepted', messageId: '-42' });
  assert.equal(seen[0].headers.authorization, 'Bearer fixture-token');
  assert.equal(seen[0].headers['content-type'], 'application/json');
  assert.equal(seen[0].method, 'POST');
  assert.equal(seen[0].path, '/send_group_msg');
  assert.deepEqual(seen[0].body, { group_id: 123456, message: [
    { type: 'text', data: { text: 'Ready\n\n页面已完成' } },
    { type: 'image', data: { file: 'base64://' + png } },
    { type: 'image', data: { file: 'base64://' + png } },
  ] });
  await send(privateChat, { text: 'hello' });
  assert.equal(seen[1].path, '/v11/send_private_msg');
  assert.equal(seen[1].headers.authorization, undefined);
  assert.deepEqual(seen[1].body, { user_id: 654321, message: [{ type: 'text', data: { text: 'hello' } }] });
  await assert.rejects(send({ ...group, userId: '2' }, message), /exactly one/);
  await assert.rejects(send({ ...group, groupId: Number.MAX_SAFE_INTEGER + 1 }, message), /safe integer/);
  await assert.rejects(send({ ...group, accessToken: 'line\nbreak' }, message), /configuration/);
  await assert.rejects(send(group, { text: ' ' }), /title or text/);
  await assert.rejects(send(group, { text: 'Hi', images: ['not-base64'] }), /Base64/);
  await assert.rejects(send(group, { text: 'Hi', images: ['data:image/jpeg;base64,' + png] }), /Base64/);
  assert.equal(seen.length, 2);
  for (mode of ['rejected', 'invalid', 'redirect']) {
    await assert.rejects(send(group, message), e =>
      /did not confirm/.test(e.message) && !e.message.includes('fixture-token'));
  }
  assert.equal(seen.length, 5);
  assert.ok(seen.every(event => event.path !== '/wrong'));
  console.log('PASS: ESM/CJS; OneBot group/private, Base64 and bytes, 6 invalid inputs blocked before I/O, 3 rejected replies, 0 retries/redirects');
} finally {
  server.closeAllConnections();
  server.close();
}
