// Exercise the real SMTP client without an account or relay. This receiver
// retains dummy messages in memory and exists for the duration of this test.
import { send } from 'openpush';
import assert from 'node:assert/strict';
import net from 'node:net';
import { once } from 'node:events';

const messages = [];
const sockets = new Set();
const commands = [];
const server = net.createServer(socket => {
  sockets.add(socket);
  socket.on('close', () => sockets.delete(socket));
  socket.setEncoding('utf8');
  socket.write('220 localhost fixture\r\n');
  let remainder = '', content;
  socket.on('data', data => {
    remainder += data;
    for (;;) {
      const i = remainder.indexOf('\r\n');
      if (i < 0) break;
      const line = remainder.slice(0, i);
      remainder = remainder.slice(i + 2);
      if (content !== undefined) {
        if (line === '.') {
          messages.push(content);
          content = undefined;
          socket.write('250 queued\r\n');
        } else content += line + '\n';
        continue;
      }
      const command = line.split(' ')[0];
      commands.push(command);
      switch (command) {
        case 'EHLO': socket.write('250-localhost\r\n250 AUTH PLAIN\r\n'); break;
        case 'AUTH': socket.write('235 OK\r\n'); break;
        case 'MAIL': socket.write('250 OK\r\n'); break;
        case 'RCPT': socket.write(line.includes('reject@') ? '550 No\r\n' : '250 OK\r\n'); break;
        case 'DATA': content = ''; socket.write('354 go\r\n'); break;
        case 'QUIT': socket.end('221 bye\r\n'); break;
        default: socket.write('500 invalid\r\n');
      }
    }
  });
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
try {
  const base = {
    provider: 'smtp', host: '127.0.0.1', port: server.address().port,
    ssl: false, starttls: false, user: 'sender@example.invalid', password: 'fixture',
    to: 'recipient@example.invalid',
  };
  const channel = { ...base, allowInsecure: true };
  const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';
  const message = { title: 'Ready', text: 'Hi <user>', images: [png, 'https://cdn.example.invalid/sample.jpg'] };
  await assert.rejects(send(base, message), TypeError);
  await assert.rejects(send({ ...channel, host: 'mail.example.invalid' }, message), TypeError);
  await assert.rejects(send(channel, { title: 'bad\nBcc: invalid', text: 'fail' }), TypeError);
  assert.equal(sockets.size, 0);
  assert.equal((await send(channel, message)).state, 'accepted');
  assert.equal(messages.length, 1);
  assert.match(messages[0], /Subject: Ready/i);
  assert.match(messages[0], /Content-Type: multipart\/related/i);
  assert.match(messages[0], /Content-Type: image\/png/i);
  assert.match(messages[0], /Content-ID: <[^>]+@openpush\.local>/i);
  assert.match(messages[0], /Content-Disposition: inline/i);
  assert.ok(messages[0].replace(/\s/g, '').includes(png));
  await assert.rejects(send({ ...channel, to: 'reject@example.invalid' }, message), /unconfirmed/);
  assert.equal(messages.length, 1);
  assert.equal(commands.filter(x => x === 'DATA').length, 1);
  assert.equal(commands.filter(x => x === 'AUTH').length, 2);
  console.log('PASS: real SMTP loopback, multipart CID, TLS guard, no retry after recipient rejection');
} finally {
  for (const socket of sockets) socket.destroy();
  server.close();
}
