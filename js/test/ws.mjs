import { send } from 'openpush';
import { WebSocketServer } from 'ws';
import { once } from 'node:events';
import assert from 'node:assert/strict';

const server = new WebSocketServer({ host: '127.0.0.1', port: 0 });
await once(server, 'listening');
const calls = [];
server.on('connection', (socket, request) => {
  socket.on('message', raw => {
    const data = JSON.parse(raw);
    calls.push({ data, auth: request.headers.authorization });
    socket.send(JSON.stringify({ post_type: 'message', message: 'ignored' }));
    const reply = { echo: data.echo, status: 'ok', retcode: calls.length === 1 ? 0 : 1, data: { message_id: -25 } };
    socket.send(JSON.stringify(reply));
  });
});
try {
  const endpoint = 'ws://127.0.0.1:' + server.address().port;
  const config = { provider: 'onebotv11', endpoint, user_id: '42', token: 'test' };
  const message = { text: 'Ready', images: ['https://img.example/preview.png'] };
  assert.equal((await send(config, message)).messageId, '-25');
  assert.equal(calls[0].auth, 'Bearer test');
  assert.equal(calls[0].data.action, 'send_private_msg');
  assert.equal(calls[0].data.params.user_id, 42);
  assert.equal(calls[0].data.params.message[1].data.file, message.images[0]);
  await assert.rejects(send(config, message), /did not confirm/);
  await assert.rejects(send({ ...config, endpoint: 'ws://example.invalid' }, message), TypeError);
  assert.equal(calls.length, 2);
  console.log('PASS: OneBot forward WebSocket auth, echo filter, image URL, rejection, no retries');
} finally {
  server.close();
}
