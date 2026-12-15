package openpush

import (
	"context"
	"encoding/json"
	"net/url"
	"sort"
	"strings"
)

// Options follows the Python provider setting names. NewClient takes a
// snapshot; mutating the input map cannot redirect or alter a later send.
type Options map[string]any

func (o Options) s(key string) string { return asText(o[key]) }
func (o Options) b(key string) bool   { v, _ := o[key].(bool); return v }
func (o Options) copy(dst object, keys string) {
	for _, k := range strings.Fields(keys) {
		if o[k] != nil {
			dst[k] = o[k]
		}
	}
}
func (o Options) required(keys string) bool {
	for _, k := range strings.Fields(keys) {
		if !nonblank(o.s(k)) || strings.ContainsAny(o.s(k), "\r\n") {
			return false
		}
	}
	return true
}

type spec struct{ required, optional string }

var builtins = map[string]spec{
	"bark":            {"", "device_key key base_url subtitle level volume badge call autoCopy autocopy copy sound icon group isArchive isarchive url action id"},
	"custom":          {"url", "method datatype data headers"},
	"dingtalk":        {"token", "secret markdown"},
	"discord":         {"webhook", "username avatar_url color"},
	"gotify":          {"url token", "priority"},
	"lark":            {"webhook", "keyword sign"},
	"ntfy":            {"url topic", "tags priority actions click attach markdown icon filename delay email call sequence_id username password token"},
	"onebotv11":       {"endpoint", "token access_token user_id group_id path message_type"},
	"pushdeer":        {"pushkey", "url type"},
	"pushplus":        {"token", "topic markdown channel webhook callbackUrl"},
	"qmsg":            {"key", "mode qq"},
	"qqbot":           {"app_id app_secret target", "target_type allow_proactive message_id event_id markdown"},
	"serverchan":      {"sckey", ""},
	"serverchanturbo": {"sctkey", "channel openid"},
	"smtp":            {"host user password", "port From To subject ssl starttls allow_insecure"},
	"telegram":        {"token", "chat_id userid markdown api_url"},
	"wechatworkapp":   {"corpid corpsecret agentid", "touser markdown media_id custom_url"},
	"wechatworkbot":   {"key", "markdown link"},
	"wpush":           {"apikey", "channel topic_code"},
}
var aliases = map[string]string{"feishu": "lark", "qq": "qqbot", "qq_official": "qqbot", "gocqhttp": "onebotv11", "onebot-v11": "onebotv11", "onebot_v11": "onebotv11"}

// Providers lists canonical built-in names, excluding aliases.
func Providers() []string {
	out := make([]string, 0, len(builtins))
	for name := range builtins {
		out = append(out, name)
	}
	sort.Strings(out)
	return out
}

// Client is a reusable destination. All settings are local to this instance.
type Client struct {
	tr   transport
	opts Options
	qq   *QQBot
}

// NewClient configures an outbound destination. Configure endpoints and
// credentials from a trusted source, not arbitrary incoming messages.
func NewClient(name string, settings Options) (*Client, error) {
	name = strings.ToLower(strings.TrimSpace(name))
	if canonical := aliases[name]; canonical != "" {
		name = canonical
	}
	spec, ok := builtins[name]
	if !ok {
		return nil, ErrConfig
	}
	raw, e := json.Marshal(settings)
	if e != nil {
		return nil, safe(name, ErrConfig)
	}
	decoded, e := parseObject(raw)
	opts := Options(decoded)
	if e != nil || !opts.required(spec.required) {
		return nil, safe(name, ErrConfig)
	}
	supported := " " + spec.required + " " + spec.optional + " "
	for k, v := range opts {
		if k == "" || strings.ContainsAny(k, " \r\n\t") || !strings.Contains(supported, " "+k+" ") {
			return nil, safe(name, ErrConfig)
		}
		switch k {
		case "markdown", "allow_proactive", "ssl", "starttls", "allow_insecure":
			if name == "wechatworkbot" && k == "markdown" && asText(v) == "2" {
				continue
			}
			if _, ok := v.(bool); !ok {
				return nil, safe(name, ErrConfig)
			}
		case "data", "headers", "tags", "actions", "call", "isArchive", "isarchive", "autoCopy", "autocopy", "copy":
		default:
			if v != nil && asText(v) == "" && v != "" {
				return nil, safe(name, ErrConfig)
			}
		}
	}
	c := &Client{tr: transport{name: name}, opts: opts}
	if name == "qqbot" {
		c.qq = &QQBot{AppID: opts.s("app_id"), AppSecret: opts.s("app_secret"), Target: opts.s("target"), TargetType: opts.s("target_type"), MessageID: opts.s("message_id"), EventID: opts.s("event_id"), Markdown: opts.b("markdown"), AllowProactive: opts.b("allow_proactive")}
	}
	return c, nil
}

// Send posts once and returns the provider acknowledgement.
func (c *Client) Send(m Message) (Delivery, error) { return c.SendContext(context.Background(), m) }
func (c *Client) SendContext(ctx context.Context, m Message) (Delivery, error) {
	if c == nil || ctx == nil {
		return Delivery{}, ErrConfig
	}
	if err := ctx.Err(); err != nil {
		return Delivery{}, err
	}
	d, e := c.dispatch(ctx, m)
	return d, safe(c.tr.name, e)
}

func (c *Client) dispatch(ctx context.Context, m Message) (Delivery, error) {
	o, name := c.opts, c.tr.name
	switch name {
	case "qqbot":
		return c.qq.send(ctx, m, c.tr)
	case "telegram":
		bot := Telegram{Token: o.s("token"), ChatID: first(o.s("chat_id"), o.s("userid")), Markdown: o.b("markdown")}
		if host := o.s("api_url"); host != "" {
			if len(m.Images) > 0 {
				return Delivery{}, ErrUnsupported
			}
			if !validURL("https://"+host) || strings.ContainsAny(host, "/?#") {
				return Delivery{}, ErrConfig
			}
			if !botToken.MatchString(bot.Token) || !nonblank(bot.ChatID) {
				return Delivery{}, ErrConfig
			}
			text, _, err := decodeImages(m)
			if err != nil {
				return Delivery{}, err
			}
			if len([]rune(text)) > 4096 {
				return Delivery{}, ErrConfig
			}
			// Never duplicate the token inside the body.
			body := url.Values{"chat_id": {bot.ChatID}, "text": {text}, "disable_web_page_preview": {"true"}}
			if bot.Markdown {
				body.Set("parse_mode", "MarkdownV2")
			}
			result, e := c.tr.json(ctx, request{endpoint: "https://" + host + "/bot" + bot.Token + "/sendMessage", body: body})
			if e != nil {
				return Delivery{}, e
			}
			msg, ok := result["result"].(object)
			if !ok || result["ok"] != true {
				return Delivery{}, ErrUnconfirmed
			}
			return okReceipt(name, asText(msg["message_id"])), nil
		}
		return bot.send(ctx, m, c.tr)
	case "onebotv11":
		token := first(o.s("access_token"), o.s("token"))
		if o.s("token") != "" && o.s("token") != token {
			return Delivery{}, ErrConfig
		}
		dst := OneBotV11{Endpoint: o.s("endpoint"), GroupID: o.s("group_id"), UserID: o.s("user_id"), AccessToken: token}
		return dst.send(ctx, m, c.tr, o.s("message_type"), o.s("path"))
	}
	text, images, e := decodeImages(m)
	if e != nil {
		return Delivery{}, e
	}
	n := notification{msg: m, text: text, pics: images}
	for _, img := range images {
		switch {
		case name == "custom" || name == "qmsg":
			return Delivery{}, ErrUnsupported
		case name == "lark" && !feishuKey.MatchString(img.link):
			return Delivery{}, ErrUnsupported
		case name != "lark" && feishuKey.MatchString(img.link):
			return Delivery{}, ErrUnsupported
		case img.link == "" && name != "smtp" && name != "discord":
			return Delivery{}, ErrUnsupported
		}
		n.links = append(n.links, img.link)
	}
	switch name {
	case "smtp":
		return c.email(ctx, n)
	case "wechatworkapp":
		return c.wecomApp(ctx, n)
	}
	r, err := c.prepareHTTP(n)
	if err != nil {
		return Delivery{}, err
	}
	return c.submit(ctx, r)
}

type notification struct {
	msg   Message
	text  string
	pics  []image
	links []string
}
