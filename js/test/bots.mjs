import { send, sendRich } from 'openpush';
import { strict as assert } from 'node:assert';

const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';
const image = 'https://img.example/report(1).png';
const calls = [];
const original = globalThis.fetch;
let fail, tokens = 0;
globalThis.fetch = async (url, opts) => {
  const isForm = opts.body instanceof FormData;
  const data = isForm ? opts.body : JSON.parse(opts.body);
  calls.push({ url: url.href, auth: opts.headers.get('authorization'), data,
    method: opts.method, redirect: opts.redirect });
  if (fail) return Response.json({ error: 'private-token' }, { status: fail });
  if (url.hostname === 'api.telegram.org') return Response.json({ ok: true, result: { message_id: 45 } });
  if (url.pathname.endsWith('getAppAccessToken')) {
    tokens++;
    return Response.json({ access_token: 'private-token', expires_in: 600 });
  }
  if (url.pathname.endsWith('/files')) return Response.json({ file_info: 'uploaded' });
  return Response.json({ id: 'qq-message' });
};

try {
  const tg = { provider: 'telegram', token: '1:fake', chatId: '-100' };
  assert.equal((await send(tg, { text: 'hi' })).messageId, '45');
  assert.deepEqual(calls[0].data, { chat_id: '-100', text: 'hi' });
  assert.equal(calls[0].url, 'https://api.telegram.org/bot1:fake/sendMessage');
  await send(tg, { text: 'photo', images: [png] });
  assert.ok(calls[1].url.endsWith('/sendPhoto'));
  assert.equal(calls[1].data.get('caption'), 'photo');
  assert.equal(Buffer.from(await calls[1].data.get('photo').arrayBuffer()).toString('base64'), png);
  await send({ ...tg, markdown: true }, { text: 'album', images: [image, png] });
  assert.ok(calls[2].url.endsWith('/sendMediaGroup'));
  assert.deepEqual(JSON.parse(calls[2].data.get('media')), [
    { type: 'photo', media: image, caption: 'album', parse_mode: 'MarkdownV2' },
    { type: 'photo', media: 'attach://image1' },
  ]);
  assert.equal(calls[2].data.get('image1').name, 'image-2.png');
  await sendRich(tg, [{ text: 'before' }, { image }, { text: 'after' }]);
  assert.ok(calls[3].url.endsWith('/sendRichMessage'));
  assert.deepEqual(calls[3].data.rich_message.blocks, [
    { type: 'paragraph', text: 'before' }, { type: 'photo', photo: { type: 'photo', media: image } },
    { type: 'paragraph', text: 'after' },
  ]);
  await assert.rejects(send(tg, { text: 'x'.repeat(4097) }), TypeError);
  await assert.rejects(send(tg, { text: 'x'.repeat(1025), images: [image] }), TypeError);
  await assert.rejects(send(tg, { text: 'x', images: Array(11).fill(png) }), TypeError);
  const qq = { provider: 'qqbot', app_id: '42', app_secret: 'fake', target: 'member_1' };
  await assert.rejects(send(qq, { text: 'hello' }), TypeError);
  await assert.rejects(send({ ...qq, allowProactive: true }, { text: 'hello', images: [png, image] }), TypeError);
  assert.equal(calls.length, 4);
  const group = { ...qq, targetType: 'group', messageId: 'reply' };
  assert.equal((await send(group, { title: 'Review', text: 'Hi', images: [png] })).messageId, 'qq-message');
  assert.equal(calls[4].url, 'https://api.bot.qq.com/app/getAppAccessToken');
  assert.deepEqual(calls[4].data, { appId: '42', clientSecret: 'fake' });
  assert.equal(calls[5].url, 'https://api.bot.qq.com/v2/groups/member_1/files');
  assert.deepEqual(calls[5].data, { file_type: 1, file_data: png, srv_send_msg: false });
  assert.equal(calls[6].url, 'https://api.bot.qq.com/v2/groups/member_1/messages');
  assert.equal(calls[6].auth, 'QQBot private-token');
  assert.deepEqual(calls[6].data, {
    msg_id: 'reply', msg_seq: 1, msg_type: 7, media: { file_info: 'uploaded' }, content: 'Review\n\nHi',
  });
  const user = { ...qq, allow_proactive: true };
  await Promise.all([send(user, { text: 'a*b', images: [image] }), send(user, { text: 'hi' })]);
  assert.equal(tokens, 2);
  assert.equal(calls[8].url, 'https://api.bot.qq.com/v2/users/member_1/messages');
  assert.deepEqual(calls[8].data.markdown, {
    force_verify_image_resource: true, content: 'a\\*b\n\n![image](https://img.example/report%281%29.png)',
  });
  assert.deepEqual(calls[9].data, { msg_type: 0, content: 'hi' });
  fail = 401;
  await assert.rejects(send(user, { text: 'hi' }), e => !e.message.includes('private-token'));
  assert.equal(calls.length, 11);
  fail = undefined;
  await send(user, { text: 'again' });
  assert.equal(tokens, 3);
  assert.ok(calls.every(c => c.method === 'POST' && c.redirect === 'error'));
  console.log('PASS: Telegram text/photo/album/ordered blocks and QQ Bot token, upload, Markdown, opt-in and no replay');
} finally {
  globalThis.fetch = original;
}
