package openpush

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/tls"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"html"
	"io"
	"mime"
	"mime/multipart"
	"net"
	"net/mail"
	"net/smtp"
	"net/textproto"
	"strconv"
	"strings"
	"time"
)

type envelope struct {
	host, port, user, password, from string
	to                               []string
	implicit, startTLS               bool
	mail                             []byte
}

// SMTP accepts the message only after the server replies to the final DATA
// terminator. A failed QUIT after acceptance must not cause a duplicate send.
func sendMail(ctx context.Context, e envelope) error {
	ctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	d := net.Dialer{Timeout: 5 * time.Second}
	conn, err := d.DialContext(ctx, "tcp", net.JoinHostPort(e.host, e.port))
	if err != nil {
		return ErrUnconfirmed
	}
	defer conn.Close()
	done := make(chan struct{})
	defer close(done)
	go func(raw net.Conn) {
		select {
		case <-ctx.Done():
			raw.Close()
		case <-done:
		}
	}(conn)
	deadline, _ := ctx.Deadline()
	if conn.SetDeadline(deadline) != nil {
		return ErrUnconfirmed
	}
	config := &tls.Config{ServerName: e.host, MinVersion: tls.VersionTLS12}
	if e.implicit {
		secure := tls.Client(conn, config)
		if secure.HandshakeContext(ctx) != nil {
			return ErrUnconfirmed
		}
		conn = secure
	}
	client, err := smtp.NewClient(conn, e.host)
	if err != nil {
		return ErrUnconfirmed
	}
	defer client.Close()
	if e.startTLS && client.StartTLS(config) != nil {
		return ErrUnconfirmed
	}
	if client.Auth(smtp.PlainAuth("", e.user, e.password, e.host)) != nil || client.Mail(e.from) != nil {
		return ErrUnconfirmed
	}
	for _, addr := range e.to {
		if client.Rcpt(addr) != nil {
			return ErrUnconfirmed
		}
	}
	w, err := client.Data()
	if err != nil {
		return ErrUnconfirmed
	}
	if _, e := w.Write(e.mail); e != nil {
		return ErrUnconfirmed
	}
	if w.Close() != nil {
		return ErrUnconfirmed
	}
	_ = client.Quit()
	return nil
}

func (c *Client) email(ctx context.Context, n notification) (Delivery, error) {
	o := c.opts
	e := envelope{host: o.s("host"), port: o.s("port"), user: o.s("user"), password: o.s("password")}
	e.implicit = e.port != "587"
	if o["ssl"] != nil {
		e.implicit = o.b("ssl")
	}
	e.startTLS = !e.implicit
	if o["starttls"] != nil {
		e.startTLS = o.b("starttls")
	}
	if e.startTLS && e.implicit {
		return Delivery{}, ErrConfig
	}
	if e.port == "" || e.port == "0" {
		switch {
		case e.implicit:
			e.port = "465"
		case e.startTLS:
			e.port = "587"
		default:
			e.port = "25"
		}
	}
	if num, err := strconv.ParseUint(e.port, 10, 16); err != nil || num == 0 {
		return Delivery{}, ErrConfig
	}
	if !e.implicit && !e.startTLS && (!o.b("allow_insecure") || checkEndpoint("http://"+net.JoinHostPort(e.host, e.port)) != nil) {
		return Delivery{}, ErrConfig
	}
	subject := first(o.s("subject"), n.msg.Title, "OpenPush")
	from, to := first(o.s("From"), e.user), first(o.s("To"), e.user)
	if strings.ContainsAny(from+to+subject, "\r\n\x00") {
		return Delivery{}, ErrConfig
	}
	sender, err := mail.ParseAddress(from)
	if err != nil {
		return Delivery{}, ErrConfig
	}
	recipients, err := mail.ParseAddressList(to)
	if err != nil || len(recipients) == 0 {
		return Delivery{}, ErrConfig
	}
	e.from = sender.Address
	for _, v := range recipients {
		e.to = append(e.to, v.Address)
	}
	e.mail, err = renderMail(from, to, subject, n)
	if err != nil {
		return Delivery{}, err
	}
	send := sendMail
	if c.tr.smtp != nil {
		send = c.tr.smtp
	}
	if err := send(ctx, e); err != nil {
		return Delivery{}, ErrUnconfirmed
	}
	return okReceipt("smtp", ""), nil
}
func writeB64(w io.Writer, data []byte) {
	s := base64.StdEncoding.EncodeToString(data)
	for len(s) > 76 {
		io.WriteString(w, s[:76]+"\r\n")
		s = s[76:]
	}
	io.WriteString(w, s+"\r\n")
}
func mimePart(w *multipart.Writer, typ string, data []byte) {
	h := textproto.MIMEHeader{"Content-Type": {typ + "; charset=UTF-8"}, "Content-Transfer-Encoding": {"base64"}}
	p, _ := w.CreatePart(h)
	writeB64(p, data)
}

func renderMail(from, to, subject string, n notification) ([]byte, error) {
	var out bytes.Buffer
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return nil, ErrConfig
	}
	uid := hex.EncodeToString(nonce[:])
	fmt.Fprintf(&out, "Date: %s\r\nMessage-ID: <%s@openpush.local>\r\nFrom: %s\r\nTo: %s\r\nSubject: %s\r\nMIME-Version: 1.0\r\n",
		time.Now().Format(time.RFC1123Z), uid, from, to, mime.QEncoding.Encode("utf-8", subject))
	text := first(n.msg.Text, n.msg.Title)
	if len(n.pics) == 0 {
		out.WriteString("Content-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n")
		writeB64(&out, []byte(text))
		return out.Bytes(), nil
	}
	alt := multipart.NewWriter(&out)
	fmt.Fprintf(&out, "Content-Type: multipart/alternative; boundary=%q\r\n\r\n", alt.Boundary())
	mimePart(alt, "text/plain", []byte(text))
	var body strings.Builder
	body.WriteString("<html><body><p>" + strings.ReplaceAll(html.EscapeString(text), "\n", "<br>") + "</p>")
	var binary []image
	for _, img := range n.pics {
		src := img.link
		if src == "" {
			img.name = uid + "-" + strconv.Itoa(len(binary)) + "@openpush.local"
			binary = append(binary, img)
			src = "cid:" + img.name
		}
		body.WriteString(`<p><img src="` + html.EscapeString(src) + `" alt="Image"></p>`)
	}
	body.WriteString("</body></html>")
	if len(binary) == 0 {
		mimePart(alt, "text/html", []byte(body.String()))
	} else {
		var rel bytes.Buffer
		nested := multipart.NewWriter(&rel)
		mimePart(nested, "text/html", []byte(body.String()))
		for _, img := range binary {
			h := textproto.MIMEHeader{"Content-Type": {img.mime}, "Content-Disposition": {`inline; filename="` + img.filename + `"`}, "Content-ID": {"<" + img.name + ">"}, "Content-Transfer-Encoding": {"base64"}}
			p, _ := nested.CreatePart(h)
			writeB64(p, img.data)
		}
		nested.Close()
		dest, _ := alt.CreatePart(textproto.MIMEHeader{"Content-Type": {fmt.Sprintf("multipart/related; boundary=%q", nested.Boundary())}})
		dest.Write(rel.Bytes())
	}
	alt.Close()
	return out.Bytes(), nil
}
