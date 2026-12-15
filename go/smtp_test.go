package openpush

import (
	"bufio"
	"fmt"
	"net"
	"strings"
	"testing"
	"time"
)

// Exercise the outbound SMTP conversation against loopback only. The
// production default is TLS; this fixture explicitly opts into local testing.
func TestSMTPConversation(t *testing.T) {
	listener, e := net.Listen("tcp", "127.0.0.1:0")
	if e != nil {
		t.Fatal(e)
	}
	defer listener.Close()
	_, port, _ := net.SplitHostPort(listener.Addr().String())
	done := make(chan string, 1)
	go func() {
		c, e := listener.Accept()
		if e != nil {
			done <- "accept failed"
			return
		}
		defer c.Close()
		c.SetDeadline(time.Now().Add(5 * time.Second))
		fmt.Fprint(c, "220 localhost ESMTP\r\n")
		in := bufio.NewReader(c)
		var msg strings.Builder
		for {
			cmd, e := in.ReadString('\n')
			if e != nil {
				done <- "unexpected end"
				return
			}
			switch strings.Fields(cmd)[0] {
			case "EHLO":
				fmt.Fprint(c, "250-localhost\r\n250 AUTH PLAIN\r\n")
			case "AUTH":
				fmt.Fprint(c, "235 authenticated\r\n")
			case "MAIL", "RCPT":
				fmt.Fprint(c, "250 accepted\r\n")
			case "DATA":
				fmt.Fprint(c, "354 go ahead\r\n")
				for {
					line, e := in.ReadString('\n')
					if e != nil {
						done <- "truncated"
						return
					}
					if line == ".\r\n" {
						break
					}
					msg.WriteString(line)
				}
				fmt.Fprint(c, "250 queued\r\n")
			case "QUIT":
				fmt.Fprint(c, "221 bye\r\n")
				done <- msg.String()
				return
			default:
				done <- "unknown command"
				return
			}
		}
	}()
	cli, e := NewClient("smtp", Options{"host": "127.0.0.1", "port": port, "user": "sender@example.invalid", "password": "fixture-only", "To": "demo@example.invalid", "ssl": false, "starttls": false, "allow_insecure": true})
	if e != nil {
		t.Fatal(e)
	}
	d, e := cli.Send(Message{Title: "mail", Text: "Hello", Images: []string{testPNG}})
	if e != nil || d.State != "accepted" {
		t.Fatal("SMTP failed", e)
	}
	raw := <-done
	for _, s := range []string{"Subject: mail", "multipart/alternative", "multipart/related", "Content-ID: <", "image/png", "inline; filename="} {
		if !strings.Contains(raw, s) {
			t.Error("missing:", s)
		}
	}
}
