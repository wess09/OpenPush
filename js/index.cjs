'use strict';

const { input, message } = require('./lib/common.cjs');
const { telegram, qqbot, sendRich } = require('./lib/bots.cjs');
const { onebotv11 } = require('./lib/onebot.cjs');
const { smtp } = require('./lib/smtp.cjs');
const web = require('./lib/webhooks.cjs');
const rich = require('./lib/conditional.cjs');

const channels = {
  bark: [web.bark, 'url'],
  custom: [web.custom, ''],
  dingtalk: [web.dingtalk, 'url'],
  discord: [web.discord, 'url bytes'],
  gotify: [web.gotify, 'url'],
  lark: [web.lark, 'key'],
  ntfy: [web.ntfy, 'url'],
  onebotv11: [onebotv11, 'url bytes'],
  pushdeer: [web.pushdeer, 'url'],
  pushplus: [rich.pushplus, 'url'],
  qmsg: [web.qmsg, ''],
  qqbot: [qqbot, 'url bytes'],
  serverchan: [web.serverchan, 'url'],
  serverchanturbo: [web.serverchan, 'url'],
  smtp: [smtp, 'url bytes'],
  telegram: [telegram, 'url bytes'],
  wechatworkapp: [rich.wechatworkapp, 'url'],
  wechatworkbot: [rich.wechatworkbot, 'url'],
  wpush: [rich.wpush, 'url'],
};

const aliases = {
  feishu: 'lark', qq: 'qqbot', qq_official: 'qqbot', gocqhttp: 'onebotv11',
  'onebot-v11': 'onebotv11', onebot_v11: 'onebotv11',
};

exports.providers = function providers() {
  return Object.fromEntries(Object.entries(channels).map(([name, [, media]]) => [
    name, !media ? 'text' : Object.hasOwn(rich, name) ? 'conditional_rich' : 'text_and_images',
  ]));
};

exports.send = async function send(channel, notification) {
  input(channel && typeof channel === 'object' && typeof channel.provider === 'string', 'Invalid provider');
  const name = channel.provider;
  const provider = Object.hasOwn(aliases, name) ? aliases[name] : name;
  input(Object.hasOwn(channels, provider), 'Unsupported provider');
  const [adapter, media] = channels[provider];
  return adapter(channel, message(notification, media));
};

exports.sendRich = sendRich;
