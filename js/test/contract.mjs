// Extra offline parity checks. Never contacts a remote provider.
import { send } from 'openpush';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createRequire } from 'node:module';

const pkg = createRequire(import.meta.url)('openpush/package.json');
for (const key of ['os', 'cpu', 'libc', 'optionalDependencies']) {
  assert.equal(pkg[key], undefined, 'Unexpected platform-specific metadata: ' + key);
}
let mode = 'large';
const requests = [];
const server = createServer(async (request, response) => {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  requests.push(Buffer.concat(chunks).toString());
  if (mode === 'decimal') return response.end('{"status":"ok","retcode":0.0,"data":{"message_id":1}}');
  if (mode === 'decimal-id') return response.end('{"status":"ok","retcode":0,"data":{"message_id":42.0}}');
  if (mode === 'oversize') return response.end('x'.repeat(1024 * 1024 + 1));
  if (mode === 'status') {
    response.statusCode = 429;
    return response.end('fixture-secret');
  }
  if (mode === 'truncated') {
    response.setHeader('content-length', 2000);
    response.write('{"status":'); response.socket.destroy(); return;
  }
  if (mode === 'bad-json') return response.end('{"status":"ok","token":"fixture-secret"');
  if (mode === 'async') return response.end('{"status":"async","retcode":1,"data":{"message_id":1}}');
  response.end('{"status":"ok","retcode":0,"data":{"message_id":' +
    (mode === 'large' ? '9007199254740993' : '"9007199254740993"') + '}}');
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
try {
  const endpoint = 'http://127.0.0.1:' + server.address().port;
  const channel = { provider: 'onebotv11', endpoint, groupId: '9223372036854775807', accessToken: 'fixture-secret' };
  const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';
  const message = { text: 'Ready "你好"', images: ['data:image/png;base64,' + png, 'base64://' + png] };
  assert.equal((await send(channel, message)).messageId, '9007199254740993');
  assert.match(requests[0], /"group_id":9223372036854775807,/);
  assert.ok(!requests[0].includes('fixture-secret'));
  const body = JSON.parse(requests[0]);
  assert.deepEqual(body.message.map(segment => segment.data.file), [undefined, 'base64://' + png, 'base64://' + png]);
  mode = 'string';
  assert.equal((await send(channel, message)).messageId, '9007199254740993');
  const invalid = [
    { groupId: '0' }, { groupId: '-1' }, { groupId: '04' }, { groupId: '9223372036854775808' },
    { groupId: '3,"user_id":4' }, { groupId: undefined }, { provider: 'gocq' },
    { endpoint: 'file:///tmp/none' }, { endpoint: 'http://example.invalid' },
    { endpoint: endpoint + '/?token=fixture-secret' },
    { endpoint: endpoint.replace('http://', 'http://u:p@') },
    { extra: 'ignored' }, { accessToken: '\n' },
  ];
  for (const change of invalid) await assert.rejects(send({ ...channel, ...change }, message), TypeError);
  const tooBig = Buffer.alloc(10 * 1024 * 1024 + 1);
  Buffer.from(png, 'base64').copy(tooBig);
  const nine = tooBig.subarray(0, 9 * 1024 * 1024);
  for (const images of [[tooBig], [nine, nine, nine], ['relative.png'], ['http://example.invalid/image'],
    [png + '\n'], ['data:image/gif;base64,' + png], ['AA==']]) {
    await assert.rejects(send(channel, { text: 'x', images }), /Base64/);
  }
  assert.equal(requests.length, 2);
  for (mode of ['oversize', 'status', 'truncated', 'bad-json', 'async', 'decimal', 'decimal-id']) {
    await assert.rejects(send(channel, message), e =>
      /did not confirm/.test(e.message) && !e.message.includes('fixture-secret'));
  }
  assert.equal(requests.length, 9);
  console.log('PASS: platform-neutral metadata; precise 64-bit IDs; 20 malformed/oversized inputs stopped before I/O; 7 response failures; no retries');
} finally {
  server.closeAllConnections();
  server.close();
}
