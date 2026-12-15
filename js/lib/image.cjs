'use strict';

const MiB = 1024 * 1024;
const MAX_IMAGE = 10 * MiB;
const MAX_IMAGES = 25 * MiB;
const IMAGE = 'Expected a Base64 PNG, JPEG, GIF or WebP (10 MiB per image, 25 MiB total)';
function input(ok, reason) {
  if (!ok) throw new TypeError(reason);
}

function record(value, fields, reason) {
  input(value !== null && typeof value === 'object' && !Array.isArray(value), reason);
  input(Object.keys(value).every(key => fields.includes(key)), reason);
  return { ...value };
}

function mime(bytes) {
  if (bytes.subarray(0, 8).toString('hex') === '89504e470d0a1a0a') return 'image/png';
  if (bytes.subarray(0, 3).toString('hex') === 'ffd8ff') return 'image/jpeg';
  if (/^GIF8[79]a$/.test(bytes.subarray(0, 6).toString('latin1'))) return 'image/gif';
  if (bytes.subarray(0, 4).toString('latin1') === 'RIFF'
    && bytes.subarray(8, 12).toString('latin1') === 'WEBP') return 'image/webp';
  return null;
}

function imageBytes(item) {
  let bytes, declared;
  if (item instanceof Uint8Array) {
    input(item.byteLength <= MAX_IMAGE, IMAGE);
    bytes = Buffer.from(item);
  } else {
    input(typeof item === 'string', IMAGE);
    if (item.startsWith('data:')) {
      const split = item.indexOf(';base64,');
      input(split > 5, IMAGE);
      declared = item.slice(5, split);
      item = item.slice(split + 8);
    } else if (item.startsWith('base64://')) {
      item = item.slice(9);
    }
    input(item.length <= Math.ceil(MAX_IMAGE / 3) * 4, IMAGE);
    bytes = Buffer.from(item, 'base64');
    input(bytes.toString('base64') === item, IMAGE);
  }
  const actual = mime(bytes);
  input(bytes.length <= MAX_IMAGE && actual && (!declared || actual === declared), IMAGE);
  return bytes;
}

module.exports = { input, record, mime, imageBytes, MAX_IMAGES };
