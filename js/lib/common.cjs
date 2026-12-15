'use strict';

const { isIP } = require('node:net');
const { input, record, mime, imageBytes, MAX_IMAGES } = require('./image.cjs');

function string(value, field) {
  input(typeof value === 'string' && value.trim() && !/[\r\n\x00]/.test(value), 'Missing or invalid ' + field);
  return value;
}

function url(value, { local = false, base = false } = {}) {
  const error = 'Use an HTTPS URL without credentials';
  input(typeof value === 'string' && /^https?:\/\/[^/]/i.test(value)
    && !/[\\\s\x00-\x1f\x7f]/.test(value) && !value.split('/')[2].includes('@'), error);
  let parsed;
  try { parsed = new URL(value); } catch { throw new TypeError(error); }
  const h = parsed.hostname;
  const loopback = h === 'localhost' || h === '[::1]' || (isIP(h) === 4 && h.startsWith('127.'));
  input(h && !parsed.username && !parsed.password && parsed.port !== '0'
    && (parsed.protocol === 'https:' || (local && loopback)), error);
  if (base) input(!/[?#]/.test(value), 'Use a base URL without a query or fragment');
  return value;
}

function optional(s, fields) {
  const result = {};
  for (const key of fields.split(' ')) {
    if (s[key] != null) result[key] = s[key];
  }
  return result;
}

// Accept Python-style settings names as well as idiomatic JavaScript options.
function options(channel, fields) {
  const allowed = new Set(['provider', ...fields.split(' ')]);
  const result = Object.create(null);
  for (const [key, value] of Object.entries(channel)) {
    const name = key.replace(/_([a-z])/g, (_, c) => c.toUpperCase());
    input(allowed.has(name) && !Object.hasOwn(result, name), 'Unknown or duplicate provider option');
    result[name] = value;
  }
  if (result.markdown !== undefined && result.provider !== 'wechatworkbot') {
    input(typeof result.markdown === 'boolean', 'Expected boolean markdown');
  }
  return result;
}

function message(inputMessage, support) {
  const { title = '', text = '', images = [] } = record(
    inputMessage, ['title', 'text', 'images'], 'Invalid notification');
  input(typeof title === 'string' && typeof text === 'string' && Array.isArray(images), 'Invalid notification');
  input(title.trim() || text.trim(), 'A title or text is required');
  let total = 0;
  const media = Array.from(images, image => {
    if (support.includes('key')) {
      input(typeof image === 'string' && /^feishu:img_[A-Za-z0-9_-]+$/.test(image), 'Use a feishu:img_... key');
      return image.slice(7);
    }
    if (support.includes('url') && typeof image === 'string' && image.startsWith('https://')) return url(image);
    input(support.includes('bytes'), 'Unsupported image type for this provider');
    const bytes = imageBytes(image);
    total += bytes.length;
    input(total <= MAX_IMAGES, 'Base64 images exceed 25 MiB');
    return { bytes, mime: mime(bytes) };
  });
  return { title, text, combined: [title, text].filter(Boolean).join('\n\n'), images: media };
}

function filename(item, i) {
  return 'image-' + (i + 1) + '.' + item.mime.slice(6).replace('jpeg', 'jpg');
}

function multipart(fields, files) {
  const form = new FormData();
  for (const [key, value] of Object.entries(fields)) {
    form.append(key, typeof value === 'string' ? value : JSON.stringify(value));
  }
  files.forEach(({ name, item, index }) => {
    form.append(name, new Blob([item.bytes], { type: item.mime }), filename(item, index));
  });
  return form;
}

function html(text) {
  return text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#x27;');
}

function markdown(text, images) {
  const links = images.map(link => '![image](' + link.replace(/[()<>]/g, c =>
    '%' + c.charCodeAt(0).toString(16).toUpperCase()) + ')');
  return [text, ...links].filter(Boolean).join('\n\n');
}

module.exports = { input, string, record, optional, options, url, message, multipart, filename, html, markdown };
