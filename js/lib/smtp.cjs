'use strict';

const { randomUUID } = require('node:crypto');
const { input, string, options, html, filename } = require('./common.cjs');
const { confirm, accepted } = require('./wire.cjs');

async function smtp(channel, { title, text, images }) {
  const s = options(channel, 'host user password port ssl starttls allowInsecure From To from to subject');
  const host = string(s.host, 'host');
  const user = string(s.user, 'user');
  const pass = string(s.password, 'password');
  input(!/[\\/@\s?#]/.test(host), 'Invalid SMTP host');
  const secure = s.ssl ?? (Number(s.port) !== 587);
  const starttls = s.starttls ?? !secure;
  const port = Number(s.port ?? (secure ? 465 : starttls ? 587 : 25));
  input([secure, starttls, s.allowInsecure ?? false].every(value => typeof value === 'boolean')
    && !(secure && starttls) && Number.isInteger(port) && port >= 1 && port <= 65535, 'Invalid SMTP TLS or port');
  input(secure || starttls || (s.allowInsecure === true && ['127.0.0.1','::1','localhost'].includes(host)),
    'Use implicit TLS or STARTTLS for SMTP');
  const email = {
    from: string(s.from ?? s.From ?? user, 'sender'),
    to: string(s.to ?? s.To ?? user, 'recipient'),
    subject: string(s.subject ?? (title || 'OpenPush'), 'subject'),
    text: text || title, attachments: [],
  };
  if (images.length) {
    const tags = images.map((item, i) => {
      let src = item;
      if (typeof item !== 'string') {
        const cid = randomUUID() + '@openpush.local';
        email.attachments.push({
          cid, filename: filename(item, i), content: item.bytes,
          contentType: item.mime, contentDisposition: 'inline',
        });
        src = 'cid:' + cid;
      }
      return '<p><img src="' + html(src) + '" alt="Image"></p>';
    });
    email.html = '<html><body><p>' + html(email.text).replace(/\r\n?|\n/g, '<br>')
      + '</p>' + tags.join('') + '</body></html>';
  }
  let client;
  try {
    client = require('nodemailer').createTransport({
      host, port, secure, requireTLS: starttls, ignoreTLS: !secure && !starttls,
      auth: { user, pass }, tls: { rejectUnauthorized: true },
      disableFileAccess: true, disableUrlAccess: true,
      connectionTimeout: 5000, greetingTimeout: 5000, socketTimeout: 15000,
    });
    const info = await client.sendMail(email);
    confirm(info.accepted?.length && !info.rejected?.length);
    return accepted('smtp', info.messageId);
  } catch {
    confirm(false);
  } finally {
    client?.close();
  }
}

module.exports = { smtp };
