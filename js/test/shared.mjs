// Shared request snapshots are recorded from the Python implementation.
// Stub every transport. Never resolve the fixture hostnames or send a notification.
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import http from 'node:http';
import https from 'node:https';
import { createRequire } from 'node:module';
import { Readable } from 'node:stream';
import { send, providers } from 'openpush';

const require = createRequire(import.meta.url);
const root = process.argv[2] ?? fileURLToPath(new URL('../../tests/fixtures/', import.meta.url));
const load = name => JSON.parse(fs.readFileSync(join(root, name + '.json'), 'utf8'));
const tests = load('provider-contract');
const capabilities = load('provider-capabilities');
assert.deepEqual(providers(), Object.fromEntries(capabilities.map(c => [c.provider, c.capability])));
let expected, calls;
const differences = new Set();
Date.now = () => 1700000000000;

function capture(request) {
  const response = expected[calls.length]?.response;
  calls.push(request);
  assert.ok(response, 'Unexpected request');
  return response;
}

globalThis.fetch = async (url, opts) => {
  const req = { method: opts.method, url: url.href, headers: Object.fromEntries(opts.headers) };
  assert.equal(opts.redirect, 'error');
  if (opts.body instanceof FormData) {
    req.form = {};
    req.files = {};
    for (const [key, value] of opts.body) {
      if (typeof value === 'string') req.form[key] = value;
      else req.files[key] = {
        filename: value.name, mime: value.type, base64: Buffer.from(await value.arrayBuffer()).toString('base64'),
      };
    }
  } else if (opts.body instanceof URLSearchParams) req.form = Object.fromEntries(opts.body);
  else if (opts.body) req.json = JSON.parse(opts.body);
  const { json, status } = capture(req);
  return Response.json(json, { status });
};

http.request = https.request = (url, opts, callback) => {
  const req = new EventEmitter();
  req.end = body => {
    const { json, status } = capture({
      method: opts.method, url: url.href, headers: opts.headers, json: JSON.parse(body),
    });
    const data = Readable.from([Buffer.from(JSON.stringify(json))]);
    callback(Object.assign(data, { complete: true, statusCode: status }));
  };
  return req;
};

require('ws');
require.cache[require.resolve('ws')].exports = class FakeWS extends EventEmitter {
  constructor(url, opts) {
    super();
    this.url = url.href;
    this.headers = opts.headers;
    queueMicrotask(() => this.emit('open'));
  }
  send(body, callback) {
    const payload = JSON.parse(body);
    const echo = payload.echo;
    assert.ok(echo);
    payload.echo = expected[0].json.echo;
    const response = capture({ method: 'WS', url: this.url, headers: this.headers, json: payload });
    callback();
    this.emit('message', Buffer.from(JSON.stringify({ ...response.json, echo })), false);
  }
  terminate() {}
};

require('nodemailer').createTransport = config => ({
  async sendMail(mail) {
    const req = {
      method: 'SMTP', host: config.host, port: config.port, username: config.auth.user,
      tls: config.secure ? 'implicit_tls' : config.requireTLS ? 'starttls' : 'plain',
      headers: { From: mail.from, To: mail.to, Subject: mail.subject },
      plain: mail.text, files: [],
    };
    assert.equal(config.tls.rejectUnauthorized, true);
    assert.equal(config.disableFileAccess && config.disableUrlAccess, true);
    if (mail.html) req.html = mail.html;
    for (const [i, f] of mail.attachments.entries()) {
      assert.ok(req.html.includes('cid:' + f.cid));
      const cid = expected[0].files[i].cid;
      req.html = req.html.replace('cid:' + f.cid, 'cid:' + cid.slice(1, -1));
      req.files.push({ mime: f.contentType, filename: f.filename, cid, base64: f.content.toString('base64') });
    }
    const { rejected } = capture(req);
    return { accepted: rejected ? [] : [mail.to], rejected: rejected ? [mail.to] : [] };
  },
  close() {},
});

// Lark text messages include the title, even when keyword and signing
// settings are omitted. Its legacy text-only adapter required both options.
function adjust(t) {
  if (t.name === 'lark.missing_legacy_options') {
    t.outcome = 'accepted';
    t.requests = structuredClone(tests.find(x => x.name === 'lark.text').requests);
  }
  if (['lark', 'feishu'].includes(t.provider) && !t.message.images.length) {
    differences.add(t.name);
    for (const r of t.requests) r.json.content.text = [t.message.title,t.message.text].filter(Boolean).join('\n\n');
  }
}

function compare(call, template) {
  const { response, ...expected } = template;
  if (call.method !== 'SMTP') {
    const headers = new Headers(call.headers);
    for (const [key, value] of Object.entries(expected.headers)) assert.equal(headers.get(key), value);
    if (!new Headers(expected.headers).has('authorization')) assert.equal(headers.has('authorization'), false);
    delete call.headers;
    delete expected.headers;
    for (const r of [expected, call]) {
      const u = new URL(r.url);
      u.searchParams.sort();
      r.url = u.href;
      if (r.json) r.json = Object.fromEntries(Object.entries(r.json).filter(([,v]) => v != null));
      for (const key of Object.keys(r.form ?? {})) {
        if (key === 'payload_json' || key === 'media') r.form[key] = JSON.parse(r.form[key]);
        else r.form[key] = String(r.form[key]);
      }
    }
  }
  assert.deepEqual(call, expected);
}

let accepted = 0, requests = 0;
const tested = new Set();
const failures = [];
for (const original of tests) {
  const t = structuredClone(original);
  calls = [];
  adjust(t);
  expected = t.requests;
  try {
    let delivery, failure;
    try { delivery = await send({ provider: t.provider, ...t.options }, t.message); }
    catch (e) { failure = e; }
    assert.equal(calls.length, expected.length, 'Wrong request count: ' + failure?.message);
    calls.forEach((call, i) => compare(call, expected[i]));
    if (t.outcome === 'accepted') {
      assert.equal(delivery?.state, 'accepted', failure?.message);
      tested.add(delivery.provider);
      accepted++;
    } else {
      assert.ok(failure instanceof Error);
      assert.doesNotMatch(failure.message, /fixture|mock\.invalid/);
      if (t.outcome === 'unsupported') assert.ok(failure instanceof TypeError);
    }
    requests += calls.length;
  } catch (e) {
    failures.push(t.name);
    console.error(t.name, e.message.slice(0, 350));
  }
}
assert.deepEqual(failures, []);
assert.deepEqual([...tested].sort(), Object.keys(providers()).sort());
console.log('PASS:', tests.length, 'cases,', tested.size, 'channels,', accepted, 'accepted,',
  requests, 'mock requests;', differences.size, 'explicit legacy adjustments');
// A 2xx response may still be a rejected delivery. Exercise both the text
// and image request paths, including failures from nested service responses.
const rejections = load('provider-errors');
for (const sample of rejections) {
  const t = tests.find(t => t.name === sample.case);
  assert.equal(t.outcome, 'accepted');
  calls = [];
  expected = structuredClone(t.requests);
  expected.at(-1).response = sample.response;
  await assert.rejects(send({ provider: t.provider, ...t.options }, t.message), /unconfirmed|did not confirm/);
  assert.equal(calls.length, expected.length);
}
assert.equal(rejections.length, 34);
console.log('PASS:', rejections.length, 'application-level rejections despite HTTP 200');
