package conf

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"

	"google.golang.org/protobuf/proto"
)

func TestNativeRoutingLegacyProfiles(t *testing.T) {
	const endpoint = `"address":"127.0.0.1","port":31415`
	const id = `"id":"67d73a1b-729e-4d24-9815-3aaa8b033eff"`
	for _, test := range []struct {
		protocol, account, extra string
		users                    bool
	}{
		{"vless", id + `,"encryption":"none","level":4`, "", true},
		{"vmess", id + `,"security":"auto","email":"local@example.invalid"`, "", true},
		{"trojan", `"password":"sample","level":2`, "", false},
		{"shadowsocks", `"method":"aes-128-gcm","password":"sample"`, "", false},
		{"http", `"user":"sample","pass":"private","level":3`, `"headers":{"X-Test":"kept"},`, true},
		{"socks", `"user":"sample","pass":"private","level":3`, "", true},
		{"socks", "", "", false},
	} {
		t.Run(test.protocol, func(t *testing.T) {
			list := "servers"
			if test.protocol == "vless" || test.protocol == "vmess" {
				list = "vnext"
			}
			old, newSettings := endpoint, endpoint
			if test.account != "" {
				newSettings += "," + test.account
				if test.users {
					old += `,"users":[{` + test.account + `}]`
				} else {
					old += "," + test.account
				}
			}
			flat := json.RawMessage(`{` + test.extra + newSettings + `}`)
			nested := json.RawMessage(`{` + test.extra + `"custom":{"Opaque":9007199254740993},"address":null,"port":null,"` + list + `":[{` + old + `}]}`)
			before := bytes.Clone(nested)
			stored := &OutboundDetourConfig{Protocol: test.protocol, Settings: &nested, LegacyMux: json.RawMessage(`{"enabled":false,"concurrency":8}`)}
			current := &OutboundDetourConfig{Protocol: test.protocol, Settings: &flat}
			got, err := stored.Build()
			if err != nil {
				t.Fatal(err)
			}
			want, err := current.Build()
			if err != nil {
				t.Fatal(err)
			}
			if !proto.Equal(got, want) || !bytes.Equal(nested, before) {
				t.Fatal("different handler or changed input")
			}
		})
	}
}

func TestNativeRoutingLegacyProfileGuards(t *testing.T) {
	for _, fixture := range []string{
		`{"servers":[]}`, `{"servers":[{},{}]}`, `{"servers":[null]}`, `{"servers":[{"address":"localhost"}]}`,
		`{"port":1,"servers":[{"address":"localhost","port":2}]}`,
		`{"servers":[{"address":"localhost","port":2,"users":[{},{}]}]}`,
		`{"servers":[{"address":"localhost","port":2,"users":[{"pass":"secret"}]}]}`,
		`{"servers":[{"address":"localhost","port":2,"users":[{"user":"a","User":"secret"}]}]}`,
		`{"servers":[{"address":"localhost","port":2}],"SERVERS":null}`,
	} {
		_, err := nativeOutboundSettings("socks", []byte(fixture), nil)
		if err == nil || strings.Contains(err.Error(), "secret") {
			t.Fatal("accepted ambiguous settings or exposed a credential")
		}
	}
	for _, protocol := range []string{"vless", "vmess"} {
		if _, err := nativeOutboundSettings(protocol, []byte(`{"vnext":[{"address":"localhost","port":2,"users":[]}]}`), nil); err == nil {
			t.Fatal("missing user")
		}
	}
	dns := []byte(`{ "servers": ["localhost"] }`)
	if out, err := nativeOutboundSettings("dns", dns, nil); err != nil || !bytes.Equal(out, dns) {
		t.Fatal("changed DNS settings")
	}
	// TLS enforcement remains in the upstream builder, after migration.
	legacy := json.RawMessage(`{"servers":[{"address":"8.8.8.8","port":443,"password":"sample"}]}`)
	if _, err := (&OutboundDetourConfig{Protocol: "trojan", Settings: &legacy}).Build(); err == nil {
		t.Fatal("bypassed transport security")
	}
}

func TestNativeRoutingLegacyMultiplex(t *testing.T) {
	for _, protocol := range []string{"vless", "vmess"} {
		for _, test := range []struct {
			mux      string
			tcp, udp int16
		}{
			{`{"enabled":true}`, 128, 0},
			{`{"enabled":true,"concurrency":8,"xudpConcurrency":2}`, 128, 2},
			{`{"enabled":true,"concurrency":160}`, 160, 0},
			{`{"enabled":true,"concurrency":-1,"xudpConcurrency":3}`, 0, 3},
		} {
			out, err := nativeOutboundSettings(protocol, []byte(`{}`), []byte(test.mux))
			if err != nil {
				t.Fatal(err)
			}
			var result struct{ Multiplex MultiplexConfig }
			if json.Unmarshal(out, &result) != nil || result.Multiplex.MaxInnerConns != test.tcp || result.Multiplex.XudpMaxInnerConns != test.udp {
				t.Fatal("legacy limits changed")
			}
		}
		modern := []byte(`{"multiplex":{"maxInnerConns":4}}`)
		if out, err := nativeOutboundSettings(protocol, modern, []byte(`{"enabled":false}`)); err != nil || !bytes.Equal(out, modern) {
			t.Fatal("rewrote explicit multiplex")
		}
		if _, err := nativeOutboundSettings(protocol, modern, []byte(`{"enabled":true}`)); err == nil {
			t.Fatal("accepted conflicting pools")
		}
		if _, err := nativeOutboundSettings(protocol, []byte(`{}`), []byte(`{"enabled":true,"xudpConcurrency":-1}`)); err == nil {
			t.Fatal("silently shared disabled UDP pool")
		}
	}
}
