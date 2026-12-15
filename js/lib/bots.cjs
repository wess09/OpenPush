'use strict';

const { input, string, url, options, multipart, markdown } = require('./common.cjs');
const { request, accepted, confirm } = require('./wire.cjs');

function telegramConfig(channel) {
  const s = options(channel, 'chatId userid token markdown apiUrl');
  input(/^[A-Za-z0-9_:-]+$/.test(string(s.token, 'token')), 'Invalid Telegram token');
  input(s.chatId == null || s.userid == null, 'Use only one chat ID');
  const chatId = s.chatId ?? s.userid;
  input((typeof chatId === 'string' && chatId.trim()) || Number.isSafeInteger(chatId), 'Invalid chat ID');
  if (s.apiUrl != null) {
    input(typeof s.apiUrl === 'string' && /^[a-z0-9.-]+(?::[0-9]+)?$/i.test(s.apiUrl), 'Expected an HTTPS host');
    url('https://' + s.apiUrl, { base: true });
  }
  return { chatId, token: s.token, markdown: s.markdown, apiUrl: s.apiUrl };
}

async function telegramPost(token, method, fields, files = [], apiUrl) {
  const opts = apiUrl ? { form: { ...fields, disable_web_page_preview: true } }
    : files.length ? { body: multipart(fields, files) } : { json: fields };
  const data = await request('https://' + (apiUrl ?? 'api.telegram.org') + '/bot' + token + '/' + method, opts);
  confirm(data.ok === true && data.result != null);
  const first = Array.isArray(data.result) ? data.result[0] : data.result;
  return accepted('telegram', first?.message_id);
}

async function telegram(channel, { combined, images }) {
  const s = telegramConfig(channel);
  const fields = { chat_id: s.chatId };
  const format = s.markdown ? { parse_mode: 'MarkdownV2' } : {};
  input(images.length <= 10, 'Telegram accepts at most 10 photos');
  input(Array.from(combined).length <= (images.length ? 1024 : 4096), 'Telegram text or caption is too long');
  if (!images.length) return telegramPost(s.token, 'sendMessage', { ...fields, text: combined, ...format }, [], s.apiUrl);
  input(!s.apiUrl, 'Telegram legacy apiUrl is text-only');
  const caption = { caption: combined, ...format };
  if (images.length === 1) {
    const [item] = images;
    if (typeof item === 'string') {
      return telegramPost(s.token, 'sendPhoto', { ...fields, ...caption, photo: item });
    }
    return telegramPost(s.token, 'sendPhoto', { ...fields, ...caption }, [{ name: 'photo', item, index: 0 }]);
  }
  const files = [];
  fields.media = images.map((item, index) => {
    if (typeof item === 'string') return { type: 'photo', media: item };
    const name = 'image' + index;
    files.push({ name, item, index });
    return { type: 'photo', media: 'attach://' + name };
  });
  Object.assign(fields.media[0], caption);
  return telegramPost(s.token, 'sendMediaGroup', fields, files);
}

async function sendRich(channel, parts) {
  input(channel?.provider === 'telegram' && Array.isArray(parts) && parts.length, 'Use Telegram blocks');
  const s = telegramConfig(channel);
  input(!s.markdown && !s.apiUrl, 'Rich blocks accept plain text on the official API');
  const blocks = Array.from(parts, part => {
    input(part && Object.keys(part).length === 1, 'Expected one text or image per block');
    if (typeof part.text === 'string' && part.text.trim()) return { type: 'paragraph', text: part.text };
    return { type: 'photo', photo: { type: 'photo', media: url(part.image) } };
  });
  return telegramPost(s.token, 'sendRichMessage', { chat_id: s.chatId, rich_message: { blocks } });
}

// Scope reusable access tokens to the caller's configuration object. A changed
// app ID or secret invalidates the entry. Concurrent requests share a login.
const sessions = new WeakMap();
const qqOrigin = 'https://api.bot.qq.com';
async function qqPost(path, json, session) {
  const token = session?.token;
  const result = await request(qqOrigin + path, {
    json, headers: token ? { Authorization: 'QQBot ' + token } : {},
    onUnauthorized() { if (token && session.token === token) session.expiry = 0; },
  });
  confirm(result.code === undefined || result.code === 0 || result.code === '0');
  return result;
}

async function qqToken(channel, appId, appSecret) {
  let session = sessions.get(channel);
  if (!session || session.appId !== appId || session.appSecret !== appSecret) {
    session = { appId, appSecret, expiry: 0 };
    sessions.set(channel, session);
  }
  const now = performance.now();
  if (now < session.expiry) return session;
  if (!session.pending) {
    session.pending = qqPost('/app/getAppAccessToken', { appId, clientSecret: appSecret })
      .then(({ access_token: token, expires_in: ttl }) => {
        confirm(typeof token === 'string' && /^[!-~]+$/.test(token) &&
          (Number.isSafeInteger(ttl) || typeof ttl === 'string') && /^\d{1,9}$/.test(String(ttl)) && Number(ttl) > 0);
        session.token = token;
        session.expiry = now + (Number(ttl) - 60) * 1000;
      }).finally(() => { delete session.pending; });
  }
  await session.pending;
  return session;
}

async function qqbot(channel, { combined, images }) {
  const s = options(channel, 'appId appSecret target targetType allowProactive messageId eventId markdown');
  const group = s.targetType === 'group';
  input(group || s.targetType == null || s.targetType === 'user', 'Use user or group');
  input(/^[A-Za-z0-9_-]+$/.test(string(s.target, 'target')), 'Expected a QQ OpenID');
  input(s.allowProactive === undefined || typeof s.allowProactive === 'boolean', 'Invalid allowProactive');
  input(s.messageId == null || s.eventId == null, 'Specify only one reply ID');
  const data = {};
  if (s.messageId != null) Object.assign(data, { msg_id: string(s.messageId, 'messageId'), msg_seq: 1 });
  else if (s.eventId != null) data.event_id = string(s.eventId, 'eventId');
  else input(s.allowProactive === true, 'Supply a reply ID or explicitly allow proactive QQ messages');
  const binary = images.some(item => typeof item !== 'string');
  if (binary) {
    input(images.length === 1 && !s.markdown, 'QQ upload requires a single image and plain text');
  } else if (images.length || s.markdown) {
    const text = s.markdown ? combined : combined.replace(/[\\\x60*_{}\[\]()#+!~<>|=-]/g, '\\$&');
    Object.assign(data, { msg_type: 2, markdown: {
      content: markdown(text, images), force_verify_image_resource: true,
    } });
  } else Object.assign(data, { msg_type: 0, content: combined });
  const base = '/v2/' + (group ? 'groups/' : 'users/') + s.target;
  const session = await qqToken(channel, string(s.appId, 'appId'), string(s.appSecret, 'appSecret'));
  if (binary) {
    const upload = await qqPost(base + '/files', {
      file_type: 1, file_data: images[0].bytes.toString('base64'), srv_send_msg: false,
    }, session);
    confirm(typeof upload.file_info === 'string' && upload.file_info.trim());
    Object.assign(data, { msg_type: 7, media: { file_info: upload.file_info }, content: combined });
  }
  const result = await qqPost(base + '/messages', data, session);
  confirm(typeof result.id === 'string' && result.id.trim());
  return accepted('qqbot', result.id);
}

module.exports = { telegram, qqbot, sendRich };
