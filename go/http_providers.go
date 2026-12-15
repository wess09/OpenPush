package openpush

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"html"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
)

func addQuery(raw string, params url.Values) string {
	u, e := url.Parse(raw)
	if e != nil || u.Fragment != "" {
		return ""
	}
	q := u.Query()
	for k, v := range params {
		q[k] = v
	}
	u.RawQuery = q.Encode()
	return u.String()
}

func (n notification) html() string {
	plain := html.EscapeString(first(n.msg.Text, n.msg.Title))
	var b strings.Builder
	b.WriteString("<p>" + strings.ReplaceAll(plain, "\n", "<br>") + "</p>")
	for _, link := range n.links {
		b.WriteString(`<p><img src="` + html.EscapeString(link) + `" alt="通知图片"></p>`)
	}
	return b.String()
}

var sctp = regexp.MustCompile(`^sctp([0-9]+)t`)

func (c *Client) prepareHTTP(n notification) (request, error) {
	o, name := c.opts, c.tr.name
	rich := len(n.links) > 0
	title, body := n.msg.Title, n.msg.Text
	subject := first(title, "OpenPush")
	md := markdownImages(body, n.links, true)
	if !rich && body == "" {
		md = title
	}
	switch name {
	case "custom":
		return o.custom(n)
	case "discord":
		return o.discord(n)
	case "wechatworkbot":
		return o.wecomBot(n)
	case "lark":
		return o.lark(n, time.Now())
	case "dingtalk":
		return o.ding(n, time.Now())
	case "bark":
		key := first(o.s("device_key"), o.s("key"))
		if !nonblank(key) || len(n.links) > 1 {
			return request{}, ErrConfig
		}
		dest := strings.TrimRight(first(o.s("base_url"), "https://api.day.app"), "/")
		if !strings.HasSuffix(dest, "/push") {
			dest += "/push"
		}
		d := object{"device_key": key, "title": title, "body": first(body, title)}
		o.copy(d, "subtitle level volume badge call autoCopy copy sound icon group isArchive url action id")
		if rich {
			d["image"] = n.links[0]
		}
		for alias, k := range map[string]string{"autocopy": "autoCopy", "isarchive": "isArchive"} {
			if o[alias] != nil && d[k] == nil {
				d[k] = o[alias]
			}
		}
		return request{endpoint: dest, body: d}, nil
	case "gotify":
		prio, err := strconv.Atoi(first(o.s("priority"), "0"))
		if err != nil {
			return request{}, ErrConfig
		}
		d := object{"title": title, "message": md, "priority": prio}
		if rich {
			d["extras"] = object{"client::display": object{"contentType": "text/markdown"}}
		}
		// Keep the API key out of the URL, including for text-only messages.
		return request{endpoint: strings.TrimRight(o.s("url"), "/") + "/message", headers: map[string]string{"X-Gotify-Key": o.s("token")}, body: d}, nil
	case "ntfy":
		d := object{"topic": o.s("topic"), "message": md}
		if title != "" {
			d["title"] = title
		}
		o.copy(d, "actions click attach markdown icon filename delay email call sequence_id")
		if rich {
			d["markdown"] = true
		}
		if tags := o["tags"]; tags != nil {
			switch v := tags.(type) {
			case string:
				var list []string
				for _, tag := range strings.Split(v, ",") {
					if tag = strings.TrimSpace(tag); tag != "" {
						list = append(list, tag)
					}
				}
				d["tags"] = list
			case []any:
				d["tags"] = v
			default:
				return request{}, ErrConfig
			}
		}
		if o["priority"] != nil {
			p := strings.ToLower(o.s("priority"))
			level := map[string]int{"min": 1, "low": 2, "default": 3, "high": 4, "max": 5, "urgent": 5}[p]
			if level == 0 {
				level, _ = strconv.Atoi(p)
			}
			if level < 1 || level > 5 {
				return request{}, ErrConfig
			}
			d["priority"] = level
		}
		h := map[string]string{}
		if o.s("username") != "" || o.s("password") != "" {
			if !o.required("username password") {
				return request{}, ErrConfig
			}
			h["Authorization"] = "Basic " + base64.StdEncoding.EncodeToString([]byte(o.s("username")+":"+o.s("password")))
		} else if token := o.s("token"); token != "" {
			h["Authorization"] = "Bearer " + token
		}
		return request{endpoint: o.s("url"), headers: h, body: d}, nil
	case "serverchan", "serverchanturbo":
		if strings.ContainsAny(title, "\r\n") {
			return request{}, ErrConfig
		}
		key, dest, k := o.s("sckey"), "https://sc.ftqq.com", "text"
		d := url.Values{"desp": {md}}
		if name == "serverchanturbo" {
			key, dest = o.s("sctkey"), "https://sctapi.ftqq.com"
			if rich {
				k = "title"
			}
			if match := sctp.FindStringSubmatch(key); match != nil {
				dest = "https://" + match[1] + ".push.ft07.com/send"
			}
			for _, param := range []string{"channel", "openid"} {
				if v := o.s(param); v != "" {
					d.Set(param, v)
				}
			}
		}
		d.Set(k, subject)
		return request{endpoint: dest + "/" + url.PathEscape(key) + ".send", body: d}, nil
	case "qmsg":
		mode := first(o.s("mode"), "send")
		if mode != "send" && mode != "group" {
			return request{}, ErrConfig
		}
		d := url.Values{"msg": {n.text}}
		if qq := o.s("qq"); qq != "" {
			d.Set("qq", qq)
		}
		return request{endpoint: "https://qmsg.zendee.cn/" + mode + "/" + url.PathEscape(o.s("key")), body: d}, nil
	case "pushdeer":
		typ := first(o.s("type"), "markdown")
		if rich && typ != "markdown" {
			return request{}, ErrUnsupported
		}
		d := object{"pushkey": o.s("pushkey"), "type": typ, "text": subject, "desp": md}
		if !rich && title == "" {
			d["text"] = body
			delete(d, "desp")
		}
		return request{endpoint: first(o.s("url"), "https://api2.pushdeer.com/message/push"), body: d}, nil
	case "pushplus", "wpush":
		channel := first(o.s("channel"), "wechat")
		d := object{"title": subject, "content": first(body, title), "channel": channel}
		if rich {
			d["content"] = n.html()
		}
		if name == "wpush" {
			for _, v := range strings.Split(channel, ",") {
				if rich && v != "wechat" && v != "mail" {
					return request{}, ErrUnsupported
				}
			}
			o.copy(d, "apikey topic_code")
			return request{endpoint: "https://api.wpush.cn/api/v1/send", body: d}, nil
		}
		if rich && channel != "wechat" {
			return request{}, ErrUnsupported
		}
		d["template"] = "html"
		if !rich && o.b("markdown") {
			d["template"] = "markdown"
		}
		o.copy(d, "token topic webhook callbackUrl")
		return request{endpoint: "https://www.pushplus.plus/send", body: d}, nil
	}
	return request{}, ErrConfig
}

func (o Options) custom(n notification) (request, error) {
	method := strings.ToUpper(first(o.s("method"), "POST"))
	kind := first(o.s("datatype"), "json")
	if method != "GET" && method != "POST" || kind != "json" && kind != "data" {
		return request{}, ErrConfig
	}
	d := object{}
	if o["data"] != nil {
		extra, ok := o["data"].(object)
		if !ok {
			return request{}, ErrConfig
		}
		for k, v := range extra {
			d[k] = v
		}
	}
	d["title"], d["content"] = n.msg.Title, n.msg.Text
	if text, ok := d["message"].(string); ok {
		d["message"] = strings.ReplaceAll(text, "${content}", n.msg.Text)
	}
	r := request{endpoint: o.s("url"), method: method, body: d, headers: map[string]string{}}
	if o["headers"] != nil {
		h, ok := o["headers"].(object)
		if !ok {
			return request{}, ErrConfig
		}
		for k, v := range h {
			s, ok := v.(string)
			if !ok || strings.ContainsAny(s, "\r\n") {
				return request{}, ErrConfig
			}
			switch strings.ToLower(k) {
			case "host", "connection", "content-length", "transfer-encoding":
				return request{}, ErrConfig
			}
			r.headers[k] = s
		}
	}
	if method == "GET" || kind == "data" {
		form := url.Values{}
		for k, v := range d {
			s, ok := v.(string)
			if !ok {
				b, e := json.Marshal(v)
				if e != nil {
					return request{}, ErrConfig
				}
				s = string(b)
			}
			form.Set(k, s)
		}
		if method == "GET" {
			r.endpoint = addQuery(r.endpoint, form)
			r.body = nil
		} else {
			r.body = form
		}
	}
	return r, nil
}

// A 2xx alone is not delivery confirmation for services with documented
// reply fields. Do not surface untrusted error text.
func (c *Client) submit(ctx context.Context, r request) (Delivery, error) {
	code, raw, e := c.tr.do(ctx, r)
	if e != nil {
		return Delivery{}, e
	}
	name := c.tr.name
	if name == "discord" && code == 204 {
		return okReceipt(name, ""), nil
	}
	data, err := parseObject(raw)
	if name == "custom" && err != nil && !json.Valid(raw) {
		return okReceipt(name, ""), nil
	}
	if err != nil || data["ok"] == false || data["success"] == false || data["error"] != nil && data["error"] != false && data["error"] != "" {
		return Delivery{}, ErrUnconfirmed
	}
	id := asText(data["id"])
	ok := false
	switch name {
	case "bark", "pushplus":
		ok = asText(data["code"]) == "200"
	case "dingtalk", "wechatworkbot", "wechatworkapp":
		ok = asText(data["errcode"]) == "0"
	case "wpush":
		ok = asText(data["code"]) == "0"
	case "gotify", "ntfy", "discord":
		ok = nonblank(id) && data["code"] == nil
	case "qmsg":
		ok = data["success"] == true
	case "pushdeer":
		obj, valid := data["content"].(object)
		results, arr := obj["result"].([]any)
		ok = valid && asText(data["code"]) == "0" && (!arr || len(results) > 0)
	case "lark":
		ok = zeroCodes(data, "code", "StatusCode")
	case "serverchan", "serverchanturbo":
		ok = zeroCodes(data, "code", "errno")
		if nested, valid := data["data"].(object); valid && nested["errno"] != nil && asText(nested["errno"]) != "0" {
			ok = false
		}
	case "custom":
		status := strings.ToLower(getString(data["status"]))
		ok = status != "error" && status != "failed"
	}
	if !ok {
		return Delivery{}, ErrUnconfirmed
	}
	return okReceipt(name, id), nil
}
func zeroCodes(o object, keys ...string) bool {
	present := false
	for _, k := range keys {
		if val, ok := o[k]; ok {
			present = true
			if asText(val) != "0" {
				return false
			}
		}
	}
	return present
}
