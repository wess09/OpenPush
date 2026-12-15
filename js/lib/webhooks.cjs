'use strict';

const { createHmac } = require('node:crypto');
const { input, string, options, optional, url, filename, multipart, markdown } = require('./common.cjs');
const { request, confirm, accepted } = require('./wire.cjs');

function signed(key, data = '') {
  return createHmac('sha256', key).update(data).digest('base64');
}

function successCodes(data, keys) {
  const present = keys.filter(key => Object.hasOwn(data, key));
  confirm(present.length && present.every(k => data[k] === 0 || data[k] === '0'));
}

function idResponse(provider, data) {
  confirm(data.code === undefined && (Number.isSafeInteger(data.id) ||
    (typeof data.id === 'string' && data.id.trim())));
  return accepted(provider, data.id);
}

async function discord(channel, { title, text, images }) {
  const s = options(channel, 'webhook username avatarUrl color');
  const endpoint = url(s.webhook);
  input(images.length <= 10 && title.length <= 256 && text.length <= 4096, 'Discord embed limits exceeded');
  const files = [];
  const embeds = images.map(item => {
    if (typeof item === 'string') return { image: { url: item } };
    const index = files.length;
    files.push({ name: 'files[' + index + ']', item, index });
    return { image: { url: 'attachment://' + filename(item, index) } };
  });
  if (!embeds.length) embeds.push({});
  if (title) embeds[0].title = title;
  if (text) embeds[0].description = text;
  if (s.color != null) {
    input(/^\d{1,8}$/.test(String(s.color)) && Number(s.color) <= 0xffffff, 'Invalid Discord color');
    embeds[0].color = Number(s.color);
  }
  const json = { embeds, allowed_mentions: { parse: [] } };
  if (s.username != null) json.username = string(s.username, 'username');
  if (s.avatarUrl != null) json.avatar_url = url(s.avatarUrl);
  if (files.length) {
    json.attachments = files.map(({ item, index }) => ({ id: index, filename: filename(item, index) }));
  }
  const data = await request(endpoint, {
    query: { wait: true }, allowEmpty: true,
    ...(files.length ? { body: multipart({ payload_json: json }, files) } : { json }),
  });
  return data === null ? accepted('discord') : idResponse('discord', data);
}

async function lark(channel, { title, text, combined, images }) {
  const s = options(channel, 'webhook keyword sign');
  const body = [images.length ? text : combined, s.keyword].filter(Boolean).join('\n');
  let json;
  if (images.length) {
    const content = body ? [[{ tag: 'text', text: body }]] : [];
    for (const key of images) content.push([{ tag: 'img', image_key: key }]);
    json = { msg_type: 'post', content: { post: { zh_cn: { title, content } } } };
  } else json = { msg_type: 'text', content: { text: body } };
  if (s.sign) {
    json.timestamp = String(Math.floor(Date.now() / 1000));
    json.sign = signed(json.timestamp + '\n' + string(s.sign, 'sign'));
  }
  const data = await request(url(s.webhook), { json });
  successCodes(data, ['code', 'StatusCode']);
  return accepted('lark');
}

async function dingtalk(channel, { title, text, combined, images }) {
  const s = options(channel, 'token secret markdown');
  const token = string(s.token, 'token');
  const full = token.includes('://');
  const endpoint = full ? url(token) : 'https://oapi.dingtalk.com/robot/send';
  const query = full ? {} : { access_token: token };
  if (s.secret != null) {
    const secret = string(s.secret, 'secret');
    query.timestamp = String(Date.now());
    query.sign = signed(secret, query.timestamp + '\n' + secret);
  }
  const json = images.length || s.markdown
    ? { msgtype: 'markdown', markdown: {
      title: title || 'OpenPush', text: images.length ? markdown(combined, images) : text || title,
    } }
    : { msgtype: 'text', text: { content: combined } };
  successCodes(await request(endpoint, { query, json }), ['errcode']);
  return accepted('dingtalk');
}

async function ntfy(channel, { title, text, images }) {
  const s = options(channel, 'url topic token username password tags priority actions click attach markdown icon filename delay email call sequenceId');
  const json = optional(s, 'actions click attach markdown icon filename delay email call');
  json.topic = string(s.topic, 'topic');
  json.message = markdown(text, images);
  if (images.length) json.markdown = true;
  if (title) json.title = title;
  if (s.sequenceId != null) json.sequence_id = s.sequenceId;
  if (s.tags != null) {
    json.tags = typeof s.tags === 'string' ? s.tags.split(',').map(x => x.trim()).filter(Boolean) : s.tags;
    input(Array.isArray(json.tags) && json.tags.every(x => typeof x === 'string'), 'Invalid ntfy tags');
  }
  if (s.priority != null) {
    const map = { min: 1, low: 2, default: 3, high: 4, max: 5, urgent: 5 };
    const value = map[String(s.priority).toLowerCase()] ?? s.priority;
    input(/^[1-5]$/.test(String(value)), 'Invalid ntfy priority');
    json.priority = Number(value);
  }
  const headers = {};
  if (s.username != null || s.password != null) {
    const credentials = string(s.username, 'username') + ':' + string(s.password, 'password');
    headers.Authorization = 'Basic ' + Buffer.from(credentials).toString('base64');
  } else if (s.token != null) headers.Authorization = 'Bearer ' + string(s.token, 'token');
  return idResponse('ntfy', await request(s.url, { json, headers }));
}

async function gotify(channel, { title, text, images }) {
  const s = options(channel, 'url token priority');
  const endpoint = url(s.url, { local: true, base: true }).replace(/\/+$/, '') + '/message';
  const json = { title, message: markdown(text, images), priority: s.priority ?? 0 };
  input(Number.isSafeInteger(json.priority), 'Invalid Gotify priority');
  if (images.length) json.extras = { 'client::display': { contentType: 'text/markdown' } };
  const headers = { 'X-Gotify-Key': string(s.token, 'token') };
  return idResponse('gotify', await request(endpoint, { json, headers }));
}

async function serverchan(channel, { title, text, images }) {
  const turbo = channel.provider === 'serverchanturbo';
  const s = options(channel, turbo ? 'sctkey channel openid' : 'sckey');
  const key = turbo ? string(s.sctkey, 'sctkey') : string(s.sckey, 'sckey');
  input(!/[\r\n]/.test(title), 'ServerChan needs a single-line title');
  const third = /^sctp([0-9]+)t/.exec(key);
  let origin = 'https://sc.ftqq.com';
  if (turbo) origin = third ? 'https://' + third[1] + '.push.ft07.com/send' : 'https://sctapi.ftqq.com';
  const form = optional(s, 'channel openid');
  form[turbo && images.length ? 'title' : 'text'] = title || 'OpenPush';
  form.desp = markdown(text, images);
  const data = await request(origin + '/' + encodeURIComponent(key) + '.send', { form });
  successCodes(data, ['code', 'errno']);
  if (data.data?.errno != null) successCodes(data.data, ['errno']);
  return accepted(channel.provider);
}

async function pushdeer(channel, { title, text, images }) {
  const s = options(channel, 'url pushkey type');
  const json = { pushkey: string(s.pushkey, 'pushkey'), type: s.type ?? 'markdown' };
  input(!images.length || json.type === 'markdown', 'PushDeer images require Markdown');
  if (title || images.length) {
    json.text = title || 'OpenPush';
    json.desp = markdown(text, images);
  } else json.text = text;
  const data = await request(s.url ?? 'https://api2.pushdeer.com/message/push', { json });
  successCodes(data, ['code']);
  confirm(!Array.isArray(data.content?.result) || data.content.result.length > 0);
  return accepted('pushdeer');
}

async function bark(channel, { title, text, images }) {
  // Reject unsupported encryption settings instead of ever sending plaintext.
  const s = options(channel, 'deviceKey key baseUrl subtitle level volume badge call autoCopy autocopy copy sound icon group isArchive isarchive url action id');
  input(images.length <= 1, 'Bark supports one image');
  let endpoint = url(s.baseUrl ?? 'https://api.day.app', { local: true, base: true }).replace(/\/+$/, '');
  if (!endpoint.endsWith('/push')) endpoint += '/push';
  const json = {
    ...optional(s, 'subtitle level volume badge call copy sound icon group url action id'),
    device_key: string(s.deviceKey ?? s.key, 'deviceKey'), title, body: text || title,
    autoCopy: s.autoCopy ?? s.autocopy, isArchive: s.isArchive ?? s.isarchive, image: images[0],
  };
  const data = await request(endpoint, { json });
  confirm(data.code === 200 || data.code === '200');
  return accepted('bark');
}

async function qmsg(channel, { combined }) {
  const s = options(channel, 'key mode qq');
  const mode = s.mode ?? 'send';
  input(['send', 'group'].includes(mode), 'Use Qmsg send or group');
  const key = string(s.key, 'key');
  input(/^[\w-]+$/.test(key), 'Invalid Qmsg key');
  const data = await request('https://qmsg.zendee.cn/' + mode + '/' + key,
    { form: { msg: combined, ...optional(s, 'qq') } });
  confirm(data.success === true || data.code === 0 || data.code === 200);
  return accepted('qmsg');
}

async function custom(channel, { title, text }) {
  const s = options(channel, 'url method datatype headers data');
  const method = String(s.method ?? 'post').toUpperCase();
  input(method === 'GET' || method === 'POST', 'Custom accepts GET or POST');
  input(s.datatype == null || ['json','form','data'].includes(s.datatype), 'Use JSON or form data');
  for (const obj of [s.headers, s.data]) {
    input(obj == null || (typeof obj === 'object' && !Array.isArray(obj)), 'Use a mapping');
  }
  const body = { ...s.data, title, content: text };
  if (typeof body.message === 'string') body.message = body.message.replaceAll('$' + '{content}', () => text);
  const key = method === 'GET' ? 'query' : !s.datatype || s.datatype === 'json' ? 'json' : 'form';
  await request(s.url, { method, [key]: body, headers: s.headers, plain: true });
  return accepted('custom');
}

module.exports = { discord, lark, dingtalk, ntfy, gotify, serverchan, pushdeer, bark, qmsg, custom };
