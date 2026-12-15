'use strict';

const { string, options, optional, input, html, url } = require('./common.cjs');
const { confirm, request, accepted } = require('./wire.cjs');

function article({ text, title, images }) {
  const content = html(text || title).replace(/\r\n?|\n/g, '<br>');
  const tags = images.map(src => '<p><img src="' + html(src) + '" alt="通知图片"></p>');
  return '<p>' + content + '</p>' + tags.join('');
}

async function pushplus(channel, m) {
  const s = options(channel, 'token channel topic markdown webhook callbackUrl');
  const rich = m.images.length > 0;
  if (rich) input((s.channel ?? 'wechat') === 'wechat', 'Rich PushPlus is limited to WeChat');
  const json = {
    token: string(s.token, 'token'), title: m.title || 'OpenPush',
    content: rich ? article(m) : m.text || m.title, template: !rich && s.markdown ? 'markdown' : 'html',
    ...optional(s, 'topic channel webhook callbackUrl'),
  };
  if (rich) json.channel = 'wechat';
  const data = await request('https://www.pushplus.plus/send', { json });
  confirm(data.code === 200);
  return accepted('pushplus');
}

async function wpush(channel, m) {
  const s = options(channel, 'apikey topicCode channel');
  const target = string(s.channel ?? 'wechat', 'channel');
  const rich = m.images.length > 0;
  if (rich) input(target.split(',').every(x => x === 'wechat' || x === 'mail'), 'Use wechat or mail for images');
  const json = {
    apikey: string(s.apikey, 'apikey'), channel: target, topic_code: s.topicCode,
    title: m.title || (rich ? 'OpenPush' : m.text), content: rich ? article(m) : m.text || m.title,
  };
  const data = await request('https://api.wpush.cn/api/v1/send', { json });
  confirm(data.code === 0);
  return accepted('wpush');
}

const wecom = 'https://qyapi.weixin.qq.com';

async function wechatworkbot(channel, m) {
  const s = options(channel, 'key markdown link');
  const key = string(s.key, 'key');
  let endpoint = wecom + '/cgi-bin/webhook/send';
  let query = { key };
  if (key.includes('://')) {
    const target = new URL(url(key));
    input(target.origin + target.pathname === endpoint && target.searchParams.get('key'), 'Use an official WeCom webhook');
    endpoint = key;
    query = {};
  }
  let json;
  if (m.images.length) {
    input(m.images.length === 1, 'A WeCom news card takes one cover');
    const link = url(s.link);
    json = { msgtype: 'news', news: { articles: [{
      title: m.title || 'OpenPush', description: m.text || m.title, url: link, picurl: m.images[0],
    }] } };
  } else {
    input([undefined, 0, 1, 2, false, true].includes(s.markdown), 'Invalid WeCom Markdown mode');
    const type = s.markdown === 2 ? 'markdown_v2' : s.markdown ? 'markdown' : 'text';
    json = { msgtype: type, [type]: { content: m.combined } };
  }
  const data = await request(endpoint, { query, json });
  confirm(data.errcode === 0);
  return accepted('wechatworkbot');
}

async function wechatworkapp(channel, m) {
  const s = options(channel, 'corpid corpsecret agentid touser mediaId customUrl markdown');
  const base = url(s.customUrl ?? wecom, { base: true }).replace(/\/+$/, '');
  const query = { corpid: string(s.corpid, 'corpid'), corpsecret: string(s.corpsecret, 'corpsecret') };
  input(/^[1-9]\d*$/.test(String(s.agentid)) && Number.isSafeInteger(Number(s.agentid)), 'Invalid WeCom agentid');
  const json = { agentid: Number(s.agentid), touser: string(s.touser, 'touser') };
  if (m.images.length || s.mediaId != null) {
    json.msgtype = 'mpnews';
    json.mpnews = { articles: [{
      title: m.title || 'OpenPush', thumb_media_id: string(s.mediaId, 'mediaId'),
      content: article(m), digest: Array.from(m.text || m.title).slice(0, 120).join(''),
    }] };
  } else {
    json.msgtype = s.markdown ? 'markdown' : 'text';
    json[json.msgtype] = { content: m.combined };
  }
  const auth = await request(base + '/cgi-bin/gettoken', { method: 'GET', query });
  confirm(auth.errcode === 0 && typeof auth.access_token === 'string' && auth.access_token.trim());
  const data = await request(base + '/cgi-bin/message/send', {
    json, query: { access_token: auth.access_token },
  });
  confirm(data.errcode === 0 && !data.invaliduser && !data.invalidparty && !data.invalidtag && !data.unlicenseduser);
  return accepted('wechatworkapp', data.msgid);
}

module.exports = { pushplus, wpush, wechatworkbot, wechatworkapp };
