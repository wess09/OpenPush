'use strict';

const http = require('node:http');
const https = require('node:https');
const { isIP } = require('node:net');

const { randomUUID } = require('node:crypto');
const { input, options } = require('./common.cjs');

const MAX_RESPONSE = 1024 * 1024;
const CONFIG = 'Invalid OneBot v11 configuration';
const UNCONFIRMED = 'OneBot did not confirm delivery; check the destination before resending';

function target(channel) {
  const { endpoint, userId, groupId, accessToken, token, path, messageType } = options(
    channel, 'endpoint userId groupId accessToken token path messageType');
  input(token == null || accessToken == null || token === accessToken, CONFIG);
  const auth = token ?? accessToken;
  input(typeof endpoint === 'string'
    && /^(?:https?|wss?):\/\/[^/]/i.test(endpoint)
    && !/[?\u0023\s\u0000-\u001f\u007f\\]/.test(endpoint)
    && !endpoint.split('/')[2].includes('@'), CONFIG);
  let url;
  try { url = new URL(endpoint); } catch { throw new TypeError(CONFIG); }
  input(url.hostname && url.port !== '0' && !url.username && !url.password, CONFIG);
  const local = url.hostname === 'localhost' || url.hostname === '[::1]'
    || (isIP(url.hostname) === 4 && url.hostname.startsWith('127.'));
  input(['https:', 'wss:'].includes(url.protocol) || local, 'Use HTTPS or a loopback HTTP endpoint');
  input(auth == null || (typeof auth === 'string' && /^[!-~]+$/.test(auth)), CONFIG);
  input((groupId != null) !== (userId != null), 'Specify exactly one of userId or groupId');
  const recipient = groupId ?? userId;
  input(typeof recipient === 'string' || typeof recipient === 'bigint' || Number.isSafeInteger(recipient),
    'Use a decimal string, bigint, or safe integer for recipient IDs');
  const id = String(recipient);
  input(/^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n, CONFIG);
  const kind = groupId != null ? 'group' : 'private';
  const standard = 'send_' + kind + '_msg';
  input(messageType == null || messageType === kind, CONFIG);
  input(path == null || path === '/' + standard || path === '/send_msg', CONFIG);
  const action = path === '/send_msg' ? 'send_msg' : standard;
  return { url, accessToken: auth, id, action, key: groupId != null ? 'group_id' : 'user_id' };
}

function receipt(body) {
  const reply = JSON.parse(body);
  const id = reply?.data?.message_id;
  if (reply?.status !== 'ok' || reply.retcode !== 0 ||
    !(typeof id === 'number' || (typeof id === 'string' && id.trim()))) {
    throw new Error(UNCONFIRMED);
  }
  // JSON.parse rounds large integers and loses the distinction between 0
  // and 0.0. Keep the original numeric tokens in a second view of the
  // validated document, including on Node 20 (no reviver context.source).
  const tokens = /"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  const raw = JSON.parse(body.replace(tokens, s => s[0] === '"' ? s : '"' + s + '"'));
  if (raw.retcode !== '0') throw new Error(UNCONFIRMED);
  const messageId = raw.data.message_id;
  if (typeof id === 'number') {
    if (!/^-?[0-9]{1,20}$/.test(messageId)) throw new Error(UNCONFIRMED);
    const n = BigInt(messageId);
    if (n < -9223372036854775808n || n > 18446744073709551615n) throw new Error(UNCONFIRMED);
  }
  return { provider: 'onebotv11', state: 'accepted', messageId };
}

async function post(url, token, body) {
  const transport = url.protocol === 'https:' ? https : http;
  const headers = { 'content-type': 'application/json', 'content-length': Buffer.byteLength(body) };
  if (token) headers.authorization = 'Bearer ' + token;
  const response = await new Promise((resolve, reject) => {
    // No automatic redirects, retries, global agent or environment proxy.
    const request = transport.request(url, {
      method: 'POST', headers, agent: false,
      rejectUnauthorized: true,
      signal: AbortSignal.timeout(20_000),
    }, resolve);
    request.once('error', reject);
    request.end(body);
  });
  if (response.statusCode < 200 || response.statusCode >= 300) {
    response.destroy();
    throw new Error(UNCONFIRMED);
  }
  const chunks = [];
  let total = 0;
  for await (const chunk of response) {
    total += chunk.length;
    if (total > MAX_RESPONSE) throw new Error(UNCONFIRMED);
    chunks.push(chunk);
  }
  if (!response.complete) throw new Error(UNCONFIRMED);
  return receipt(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks)));
}

function viaWS(url, token, action, params) {
  const WebSocket = require('ws');
  return new Promise((resolve, reject) => {
    const echo = randomUUID();
    const socket = new WebSocket(url, {
      headers: token ? { authorization: 'Bearer ' + token } : {},
      handshakeTimeout: 5000, maxPayload: MAX_RESPONSE,
      followRedirects: false, perMessageDeflate: false, rejectUnauthorized: true,
    });
    let pending = true;
    let frames = 0;
    const timer = setTimeout(() => finish(), 20000);
    function finish(result) {
      if (!pending) return;
      pending = false;
      clearTimeout(timer);
      socket.terminate();
      if (result) resolve(result);
      else reject(new Error(UNCONFIRMED));
    }
    socket.on('error', () => finish());
    socket.once('close', () => finish());
    socket.once('open', () => socket.send(
      '{"action":"' + action + '","params":' + params + ',"echo":"' + echo + '"}',
      err => { if (err) finish(); }));
    socket.on('message', (frame, binary) => {
      if (binary || ++frames > 128) return finish();
      try {
        const body = frame.toString('utf8');
        if (JSON.parse(body)?.echo === echo) finish(receipt(body));
      } catch { finish(); }
    });
  });
}

async function onebotv11(channel, { combined, images }) {
  const { url, accessToken, key, id, action } = target(channel);
  const segments = [{ type: 'text', data: { text: combined } }];
  for (const image of images) {
    const file = typeof image === 'string' ? image : 'base64://' + image.bytes.toString('base64');
    segments.push({ type: 'image', data: { file } });
  }
  // key and id are constrained to two field names and decimal digits.
  const kind = key === 'group_id' ? 'group' : 'private';
  const extra = action === 'send_msg' ? ',"message_type":"' + kind + '"' : '';
  const body = '{"' + key + '":' + id + ',"message":' + JSON.stringify(segments) + extra + '}';
  try {
    if (url.protocol === 'ws:' || url.protocol === 'wss:') {
      return await viaWS(url, accessToken, action, body);
    }
    url.pathname = url.pathname.replace(/\/+$/, '') + '/' + action;
    return await post(url, accessToken, body);
  } catch {
    throw new Error(UNCONFIRMED);
  }
}

module.exports = { onebotv11 };
