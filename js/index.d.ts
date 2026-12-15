export type Image = string | Uint8Array;
export type Notification = ({ title: string; text?: string } | { title?: string; text: string })
  & { images?: readonly Image[] };
export type Provider =
  | 'bark' | 'custom' | 'dingtalk' | 'discord' | 'gotify' | 'lark' | 'ntfy' | 'onebotv11'
  | 'pushdeer' | 'pushplus' | 'qmsg' | 'qqbot' | 'serverchan' | 'serverchanturbo' | 'smtp'
  | 'telegram' | 'wechatworkapp' | 'wechatworkbot' | 'wpush';
export type Capability = 'text' | 'text_and_images' | 'conditional_rich';
export function providers(): Record<Provider, Capability>;
export type Delivery<P extends Provider = 'onebotv11'> = {
  provider: P;
  state: 'accepted';
} & (P extends 'onebotv11' | 'qqbot' ? { messageId: string } : { messageId?: string });

type Id = string | number | bigint;
type WithAlias<K extends string, V> = { [P in K]: V };
type Either<A extends string, B extends string, V> =
  | (WithAlias<A, V> & { [P in B]?: never })
  | (WithAlias<B, V> & { [P in A]?: never });
type SnakeKey<S extends string> = S extends ''
  ? ''
  : S extends `${infer H}${infer Tail}`
    ? `${H extends Lowercase<H> ? H : `_${Lowercase<H>}`}${SnakeKey<Tail>}`
    : S;
type Names<T> = T extends unknown ? T | { [K in keyof T as SnakeKey<K & string>]: T[K] } : never;

export type OneBotV11 = Names<{
  provider: 'onebotv11' | 'gocqhttp' | 'onebot-v11' | 'onebot_v11';
  endpoint: string;
  accessToken?: string;
  token?: string;
  path?: '/send_private_msg' | '/send_group_msg' | '/send_msg';
  messageType?: 'private' | 'group';
} & Either<'userId', 'groupId', Id>>;

export type Telegram = Names<{
  provider: 'telegram';
  token: string;
  markdown?: boolean;
  apiUrl?: string;
} & Either<'chatId', 'userid', string | number>>;

export type QQBot = Names<{
  provider: 'qqbot' | 'qq' | 'qq_official';
  appId: string;
  appSecret: string;
  target: string;
  targetType?: 'user' | 'group';
  markdown?: boolean;
} & (
  | { messageId: string; eventId?: never; allowProactive?: boolean }
  | { eventId: string; messageId?: never; allowProactive?: boolean }
  | { messageId?: never; eventId?: never; allowProactive: true }
)>;

type SMTP = {
  provider: 'smtp'; host: string; user: string; password: string;
  port?: number; ssl?: boolean; starttls?: boolean; allowInsecure?: boolean;
  from?: string; to?: string; From?: string; To?: string; subject?: string;
};
type Bark = {
  provider: 'bark'; baseUrl?: string; subtitle?: string; level?: string;
  volume?: number; badge?: number; call?: number; autoCopy?: number; copy?: string;
  sound?: string; icon?: string; group?: string; isArchive?: number; url?: string;
  action?: string; id?: string;
} & Either<'deviceKey', 'key', string>;
type Ntfy = {
  provider: 'ntfy'; url: string; topic: string; token?: string; username?: string; password?: string;
  priority?: number | 'min' | 'low' | 'default' | 'high' | 'max' | 'urgent';
  tags?: string | readonly string[]; actions?: readonly Record<string, unknown>[];
  click?: string; attach?: string; markdown?: boolean; icon?: string; filename?: string;
  delay?: string; email?: string; call?: string; sequenceId?: string;
};
type Custom = {
  provider: 'custom'; url: string; method?: 'get' | 'post' | 'GET' | 'POST';
  datatype?: 'data' | 'form' | 'json'; headers?: Record<string, string>; data?: Record<string, unknown>;
};
type Others =
  | SMTP | Bark | Ntfy | Custom
  | { provider: 'discord'; webhook: string; username?: string; avatarUrl?: string; color?: number | string }
  | { provider: 'dingtalk'; token: string; secret?: string; markdown?: boolean }
  | { provider: 'lark' | 'feishu'; webhook: string; keyword?: string; sign?: string }
  | { provider: 'gotify'; url: string; token: string; priority?: number }
  | { provider: 'serverchan'; sckey: string }
  | { provider: 'serverchanturbo'; sctkey: string; channel?: number | string; openid?: string }
  | { provider: 'pushdeer'; pushkey: string; url?: string; type?: string }
  | { provider: 'pushplus'; token: string; channel?: string; topic?: string; webhook?: string;
      callbackUrl?: string; markdown?: boolean }
  | { provider: 'qmsg'; key: string; mode?: 'send' | 'group'; qq?: string }
  | { provider: 'wpush'; apikey: string; channel?: string; topicCode?: string }
  | { provider: 'wechatworkbot'; key: string; markdown?: boolean | 0 | 1 | 2; link?: string }
  | { provider: 'wechatworkapp'; corpid: string; corpsecret: string; agentid: string | number;
      touser: string; mediaId?: string; customUrl?: string; markdown?: boolean };

export type Channel = OneBotV11 | QQBot | Telegram | Names<Others>;
export function send(channel: OneBotV11, message: Notification): Promise<Delivery<'onebotv11'>>;
export function send(channel: QQBot, message: Notification): Promise<Delivery<'qqbot'>>;
export function send(channel: Channel, message: Notification): Promise<Delivery<Provider>>;
export type Block = { text: string; image?: never } | { image: string; text?: never };
export function sendRich(channel: Telegram, blocks: readonly Block[]): Promise<Delivery<'telegram'>>;
