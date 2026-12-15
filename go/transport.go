package openpush

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"mime/multipart"
	"net/http"
	"net/textproto"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

// ErrConfig and ErrUnsupported indicate validation errors before transmission.
// ErrUnconfirmed is returned if a provider never acknowledged the message.
var (
	ErrConfig      = errors.New("openpush: invalid configuration or message")
	ErrUnsupported = errors.New("openpush: unsupported content")
)

// PushError deliberately omits credentials, request URLs and upstream text.
type PushError struct {
	Provider string
	Status   int
	Kind     error
}

func (e *PushError) Error() string {
	detail := ""
	if e.Status != 0 {
		detail = " (HTTP " + strconv.Itoa(e.Status) + ")"
	}
	return e.Provider + ": " + e.Kind.Error() + detail
}
func (e *PushError) Unwrap() error { return e.Kind }
func safe(name string, err error) error {
	if err == nil {
		return nil
	}
	var pe *PushError
	if errors.As(err, &pe) {
		return pe
	}
	switch err {
	case context.Canceled, context.DeadlineExceeded, ErrConfig, ErrUnsupported, ErrUnconfirmed:
	default:
		err = ErrConfig
	}
	return &PushError{Provider: name, Kind: err}
}

type object = map[string]any
type transport struct {
	smtp func(context.Context, envelope) error
	name string
	rt   http.RoundTripper
}

type attachment struct {
	name, filename, mime string
	data                 []byte
}
type request struct {
	endpoint, method string
	headers          map[string]string
	body             any
	files            []attachment
}

// multipartBody is only given internal field names and generated filenames.
func multipartBody(fields object, files []attachment) ([]byte, string, error) {
	var buf bytes.Buffer
	w := multipart.NewWriter(&buf)
	for key, value := range fields {
		field, ok := value.(string)
		if !ok {
			b, e := json.Marshal(value)
			if e != nil {
				return nil, "", ErrConfig
			}
			field = string(b)
		}
		if e := w.WriteField(key, field); e != nil {
			return nil, "", ErrConfig
		}
	}
	for _, f := range files {
		h := textproto.MIMEHeader{}
		h.Set("Content-Disposition", `form-data; name="`+f.name+`"; filename="`+f.filename+`"`)
		h.Set("Content-Type", f.mime)
		dst, err := w.CreatePart(h)
		if err != nil {
			return nil, "", ErrConfig
		}
		if _, err = dst.Write(f.data); err != nil {
			return nil, "", ErrConfig
		}
	}
	if w.Close() != nil {
		return nil, "", ErrConfig
	}
	return buf.Bytes(), w.FormDataContentType(), nil
}

func (r request) encode() ([]byte, string, error) {
	if len(r.files) > 0 {
		fields, ok := r.body.(object)
		if !ok {
			return nil, "", ErrConfig
		}
		return multipartBody(fields, r.files)
	}
	switch v := r.body.(type) {
	case nil:
		return nil, "", nil
	case url.Values:
		return []byte(v.Encode()), "application/x-www-form-urlencoded", nil
	case string:
		return []byte(v), "text/plain; charset=utf-8", nil
	default:
		b, e := json.Marshal(v)
		return b, "application/json", e
	}
}

// All adapters use one bounded, non-redirecting client. Tests substitute the
// transport, not the request builders or the receipt checks.
func (t transport) do(ctx context.Context, r request) (int, []byte, error) {
	if ctx == nil {
		return 0, nil, ErrConfig
	}
	if err := ctx.Err(); err != nil {
		return 0, nil, err
	}
	if r.method == "" {
		r.method = http.MethodPost
	}
	body, mime, err := r.encode()
	if err != nil {
		return 0, nil, ErrConfig
	}
	req, err := http.NewRequestWithContext(ctx, r.method, r.endpoint, bytes.NewReader(body))
	if err != nil || req.URL.User != nil || req.URL.Fragment != "" || req.URL.Hostname() == "" {
		return 0, nil, ErrConfig
	}
	if err = checkEndpoint(req.URL.Scheme + "://" + req.URL.Host); err != nil {
		return 0, nil, ErrConfig
	}
	req.GetBody = nil
	if mime != "" {
		req.Header.Set("Content-Type", mime)
	}
	for k, v := range r.headers {
		if strings.ContainsAny(v, "\r\n") {
			return 0, nil, ErrConfig
		}
		req.Header.Set(k, v)
	}
	cli := *sender
	if t.rt != nil {
		cli.Transport = t.rt
	}
	resp, err := cli.Do(req)
	if err != nil {
		if ctx.Err() != nil {
			return 0, nil, ctx.Err()
		}
		return 0, nil, ErrUnconfirmed
	}
	defer resp.Body.Close()
	code := resp.StatusCode
	fail := &PushError{Provider: t.name, Status: code, Kind: ErrUnconfirmed}
	if code < 200 || code >= 300 || resp.ContentLength > maxResponse {
		return code, nil, fail
	}
	raw, e := io.ReadAll(io.LimitReader(resp.Body, maxResponse+1))
	if e != nil || len(raw) > maxResponse || !utf8.Valid(raw) {
		return code, nil, fail
	}
	return code, raw, nil
}

func parseObject(raw []byte) (object, error) {
	var out object
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	if d.Decode(&out) != nil || out == nil || d.Decode(new(any)) != io.EOF {
		return nil, ErrUnconfirmed
	}
	return out, nil
}
func (t transport) json(ctx context.Context, r request) (object, error) {
	_, raw, e := t.do(ctx, r)
	if e != nil {
		return nil, e
	}
	return parseObject(raw)
}
func okReceipt(name, id string) Delivery {
	return Delivery{Provider: name, State: "accepted", MessageID: id}
}
func asText(value any) string {
	switch v := value.(type) {
	case string:
		return v
	case json.Number:
		return v.String()
	case int:
		return strconv.Itoa(v)
	case int32:
		return strconv.FormatInt(int64(v), 10)
	case int64:
		return strconv.FormatInt(v, 10)
	case uint64:
		return strconv.FormatUint(v, 10)
	case float64:
		if v >= -9007199254740991 && v <= 9007199254740991 && v == float64(int64(v)) {
			return strconv.FormatInt(int64(v), 10)
		}
	}
	return ""
}
func getString(v any) string { s, _ := v.(string); return s }
func nonblank(v string) bool { return strings.TrimSpace(v) != "" && utf8.ValidString(v) }
func first(vals ...string) string {
	for _, v := range vals {
		if v != "" {
			return v
		}
	}
	return ""
}
func validURL(s string) bool {
	if !nonblank(s) || strings.IndexFunc(s, func(r rune) bool { return unicode.IsSpace(r) || unicode.IsControl(r) }) >= 0 || strings.ContainsAny(s, "\\<>") {
		return false
	}
	u, e := url.Parse(s)
	return e == nil && u.Scheme == "https" && u.Hostname() != "" && u.User == nil && checkEndpoint("https://"+u.Host) == nil
}

var slug = regexp.MustCompile(`^[A-Za-z0-9_-]+$`)
var visible = regexp.MustCompile(`^[!-~]+$`)
var feishuKey = regexp.MustCompile(`^feishu:img_[A-Za-z0-9_-]+$`)

type image struct {
	link string
	attachment
}

func decodeImages(m Message) (string, []image, error) {
	if !utf8.ValidString(m.Title) || !utf8.ValidString(m.Text) {
		return "", nil, ErrConfig
	}
	text := m.Title
	if text != "" && m.Text != "" {
		text += "\n\n"
	}
	text += m.Text
	if !nonblank(text) {
		return "", nil, ErrConfig
	}
	var images []image
	total := 0
	for i, s := range m.Images {
		if validURL(s) || feishuKey.MatchString(s) {
			images = append(images, image{link: s})
			continue
		}
		encoded, n, e := normalize(s)
		if e != nil || n > maxImages-total {
			return "", nil, ErrConfig
		}
		total += n
		data, _ := base64.StdEncoding.DecodeString(encoded)
		mime := signature(data)
		ext := strings.TrimPrefix(mime, "image/")
		if ext == "jpeg" {
			ext = "jpg"
		}
		name := "image" + strconv.Itoa(i)
		images = append(images, image{attachment: attachment{name: name, filename: "image-" + strconv.Itoa(i+1) + "." + ext, mime: mime, data: data}})
	}
	return text, images, nil
}
func (i image) file() string {
	if i.link != "" {
		return i.link
	}
	return "base64://" + base64.StdEncoding.EncodeToString(i.data)
}
