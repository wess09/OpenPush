// Package openpush sends notifications using in-process Go transports.
package openpush

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

// OneBotV11 is a destination. Specify exactly one of GroupID and UserID.
// Use HTTPS except for loopback. IDs are decimal strings to avoid rounding.
type OneBotV11 struct {
	Endpoint    string `json:"endpoint"`
	AccessToken string `json:"accessToken,omitempty"`
	GroupID     string `json:"groupId,omitempty"`
	UserID      string `json:"userId,omitempty"`
}

// Message carries a title and body followed by zero or more inline images.
// Use Base64, data URIs, base64:// or HTTPS images where the provider
// supports them. Feishu accepts feishu:img_ keys. Supply at least a title or some text.
type Message struct {
	Title  string   `json:"title,omitempty"`
	Text   string   `json:"text,omitempty"`
	Images []string `json:"images,omitempty"`
}

// Delivery is the provider's acknowledgement, not a read receipt.
type Delivery struct {
	Provider  string `json:"provider"`
	State     string `json:"state"`
	MessageID string `json:"messageId"`
}

var (
	// ErrUnconfirmed means that the endpoint did not acknowledge the send.
	// The notification may already have arrived; check before retrying.
	ErrUnconfirmed = errors.New("openpush: provider did not confirm delivery; check the destination before resending")
	// ErrUnsupportedPlatform is retained for source compatibility.
	// Deprecated: the pure Go SDK does not restrict platforms.
	ErrUnsupportedPlatform = errors.New("openpush: unsupported platform")

	errConfig = errors.New("openpush: invalid OneBot v11 configuration")
)

const maxResponse = 1 << 20

// Keep request policy independent of environment proxies and http.DefaultClient.
// Each POST gets its own connection. Neither the client nor the caller's
// credentials should follow a provider's redirect to a different endpoint.
var sender = &http.Client{
	Timeout:       20 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	Transport: &http.Transport{
		DialContext:            (&net.Dialer{Timeout: 5 * time.Second}).DialContext,
		DisableKeepAlives:      true,
		DisableCompression:     true,
		MaxResponseHeaderBytes: maxResponse,
	},
}

// Send posts a notification once, with a 20-second timeout.
func (c OneBotV11) Send(m Message) (Delivery, error) {
	return c.SendContext(context.Background(), m)
}

// SendContext is like Send but lets the caller cancel early. A canceled
// request is not a guarantee that the provider did not receive the message.
func (c OneBotV11) SendContext(ctx context.Context, m Message) (Delivery, error) {
	return c.send(ctx, m, transport{name: "onebotv11"}, "", "")
}

// Reject credentials and query parameters before constructing any request.
// Only literal loopback addresses and localhost may use cleartext HTTP.
func checkEndpoint(s string) error {
	if !utf8.ValidString(s) || strings.ContainsAny(s, "?#\\") ||
		strings.IndexFunc(s, func(r rune) bool { return unicode.IsSpace(r) || unicode.IsControl(r) }) >= 0 {
		return errConfig
	}
	u, err := url.Parse(s)
	if err != nil || u.User != nil || u.Hostname() == "" || strings.HasSuffix(u.Host, ":") || u.Opaque != "" {
		return errConfig
	}
	if port := u.Port(); port != "" {
		if n, err := strconv.ParseUint(port, 10, 16); err != nil || n == 0 {
			return errConfig
		}
	}
	host := u.Hostname()
	if !strings.HasPrefix(u.Host, "[") && strings.ContainsAny(host, ":[]") {
		return errConfig
	}
	ip, ipErr := netip.ParseAddr(host)
	if strings.HasPrefix(u.Host, "[") && (ipErr != nil || !ip.Is6() || ip.Zone() != "") {
		return errConfig
	}
	local := strings.ToLower(host) == "localhost" || (ip.IsLoopback() && !ip.Is4In6())
	if u.Scheme == "https" || (u.Scheme == "http" && local) {
		return nil
	}
	return errors.New("openpush: use HTTPS or a loopback HTTP endpoint")
}

type postBody struct {
	MessageType string    `json:"message_type,omitempty"`
	GroupID     int64     `json:"group_id,omitempty"`
	UserID      int64     `json:"user_id,omitempty"`
	Message     []segment `json:"message"`
}

func (c OneBotV11) prepare(m Message) (string, postBody, error) {
	if err := checkEndpoint(c.Endpoint); err != nil {
		return "", postBody{}, err
	}
	for i := 0; i < len(c.AccessToken); i++ {
		if b := c.AccessToken[i]; b < 0x21 || b > 0x7e {
			return "", postBody{}, errConfig
		}
	}
	if (c.GroupID == "") == (c.UserID == "") {
		return "", postBody{}, errors.New("openpush: specify exactly one of UserID or GroupID")
	}
	var dest postBody
	recipient, field, action := c.GroupID, &dest.GroupID, "/send_group_msg"
	if c.UserID != "" {
		recipient, field, action = c.UserID, &dest.UserID, "/send_private_msg"
	}
	id, err := strconv.ParseInt(recipient, 10, 64)
	if err != nil || id <= 0 || strconv.FormatInt(id, 10) != recipient {
		return "", postBody{}, errConfig
	}
	*field = id // JSON integer, no float64 conversion
	dest.Message, err = m.segments()
	if err != nil {
		return "", postBody{}, err
	}
	return strings.TrimRight(c.Endpoint, "/") + action, dest, nil
}

func receipt(raw []byte) (Delivery, error) {
	// UseNumber preserves the original decimal digits, including 64-bit IDs
	// that would be rounded if decoded as float64.
	var reply map[string]any
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if dec.Decode(&reply) != nil || dec.Decode(new(any)) != io.EOF ||
		reply["status"] != "ok" || reply["retcode"] != json.Number("0") {
		return Delivery{}, ErrUnconfirmed
	}
	data, _ := reply["data"].(map[string]any)
	var id string
	switch value := data["message_id"].(type) {
	case string:
		if strings.TrimSpace(value) == "" {
			return Delivery{}, ErrUnconfirmed
		}
		id = value
	case json.Number:
		id = value.String()
		if _, err := value.Int64(); err != nil {
			if _, err := strconv.ParseUint(id, 10, 64); err != nil {
				return Delivery{}, ErrUnconfirmed
			}
		}
	default:
		return Delivery{}, ErrUnconfirmed
	}
	return Delivery{Provider: "onebotv11", State: "accepted", MessageID: id}, nil
}
