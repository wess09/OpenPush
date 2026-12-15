'use strict';

const { url, string, input } = require('./common.cjs');

function confirm(ok) {
  if (!ok) throw new Error('Delivery unconfirmed; check the destination before resending');
}

// Fail closed on redirects and cap even decompressed responses before parsing.
// Provider URLs may contain secrets: never pass network exceptions to callers.
async function request(endpoint, { query, json, form, body, headers = {}, method = 'POST',
  allowEmpty = false, plain = false, onUnauthorized } = {}) {
  const address = new URL(url(endpoint, { local: true }));
  for (const [key, value] of Object.entries(query || {})) {
    if (value != null) address.searchParams.set(key, String(value));
  }
  const h = new Headers();
  for (const [k,v] of Object.entries(headers)) {
    input(/^[a-z0-9_-]+$/i.test(k)
      && !/^(host|content-length|transfer-encoding|connection|proxy-authorization|upgrade)$/i.test(k), 'Invalid header');
    h.set(k, string(v, 'header'));
  }
  if (json !== undefined) {
    h.set('content-type','application/json');
    body = JSON.stringify(json);
  } else if (form) body = new URLSearchParams(form);
  try {
    const r = await fetch(address, { method, headers: h, body, redirect: 'error', signal: AbortSignal.timeout(20000) });
    if (r.status === 401) onUnauthorized?.();
    if (!r.ok) {
      await r.body?.cancel();
      confirm(false);
    }
    if (r.status === 204 && allowEmpty) return null;
    const chunks = [];
    let size = 0;
    if (r.body) {
      for await (const chunk of r.body) {
        size += chunk.byteLength;
        confirm(size <= 1024 * 1024);
        chunks.push(chunk);
      }
    }
    const raw = new TextDecoder('utf8', { fatal: true }).decode(Buffer.concat(chunks));
    if (plain && !raw.trim().startsWith('{')) return {};
    const data = JSON.parse(raw);
    confirm(data && typeof data === 'object' && !Array.isArray(data)
      && data.ok !== false && data.success !== false && !data.error && !/^(failed|error)$/i.test(data.status));
    return data;
  } catch {
    confirm(false);
  }
}

function accepted(provider, messageId) {
  const receipt = { provider, state: 'accepted' };
  if ((typeof messageId === 'string' && messageId.trim()) || Number.isSafeInteger(messageId)) {
    receipt.messageId = String(messageId);
  }
  return receipt;
}

module.exports = { confirm, request, accepted };
