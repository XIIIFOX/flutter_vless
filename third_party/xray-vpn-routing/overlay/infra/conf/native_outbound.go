package conf

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
)

// Accept single-endpoint profiles stored by earlier versions of the plugin.
// Only the working copy passed to the typed config loader is changed. In
// particular, DNS servers, inbound users and subscription data are untouched.
func nativeOutboundSettings(protocol string, raw, mux json.RawMessage) ([]byte, error) {
	protocol = strings.ToLower(protocol)
	list := "servers"
	switch protocol {
	case "vless", "vmess":
		list = "vnext"
	case "shadowsocks", "trojan", "socks", "http":
	default:
		return raw, nil
	}
	settings, err := nativeObject(raw)
	if err != nil {
		return nil, err
	}
	nested, legacy := settings[list]
	if legacy {
		delete(settings, list)
		if string(nested) != "null" {
			if err := flattenNativeEndpoint(settings, nested, protocol); err != nil {
				return nil, err
			}
		}
	}
	if list == "vnext" && len(mux) != 0 {
		var old struct {
			Enabled         bool
			Concurrency     int16
			XudpConcurrency int16
			XudpProxyUDP443 string
		}
		if json.Unmarshal(mux, &old) != nil {
			return nil, errors.New("invalid legacy mux settings")
		}
		if old.Enabled {
			if settings["multiplex"] != nil || old.XudpConcurrency < 0 || (old.Concurrency < 0 && old.XudpConcurrency == 0) {
				return nil, errors.New("ambiguous legacy mux policy: specify settings.multiplex explicitly")
			}
			// The previous handler raised [0,128] to 128. Negative TCP
			// concurrency disabled TCP sharing without disabling a UDP pool.
			limit := old.Concurrency
			if limit < 0 {
				limit = 0
			} else if limit < 128 {
				limit = 128
			}
			settings["multiplex"], err = json.Marshal(MultiplexConfig{
				MaxInnerConns: limit, XudpMaxInnerConns: old.XudpConcurrency, XudpProxyUDP443: old.XudpProxyUDP443,
			})
			if err != nil {
				return nil, err
			}
			legacy = true
		}
	}
	if !legacy {
		return raw, nil
	}
	return json.Marshal(settings)
}

type nativeFields map[string]json.RawMessage

// Match schema field names case-insensitively without folding the contents
// of address, credentials, headers, or protocol-specific nested objects.
func nativeObject(raw json.RawMessage) (nativeFields, error) {
	d := json.NewDecoder(bytes.NewReader(raw))
	object, err := d.Token()
	if err != nil || object != json.Delim('{') {
		return nil, errors.New("expected outbound settings object")
	}
	fields := nativeFields{}
	for d.More() {
		token, err := d.Token()
		key, ok := token.(string)
		if err != nil || !ok {
			return nil, errors.New("invalid outbound field")
		}
		key = strings.ToLower(key)
		if _, found := fields[key]; found {
			return nil, errors.New("duplicate outbound field")
		}
		var value json.RawMessage
		if d.Decode(&value) != nil {
			return nil, errors.New("invalid outbound value")
		}
		fields[key] = value
	}
	if _, err := d.Token(); err != nil {
		return nil, errors.New("invalid outbound object")
	}
	return fields, nil
}

func flattenNativeEndpoint(dst nativeFields, raw json.RawMessage, protocol string) error {
	var servers []json.RawMessage
	if json.Unmarshal(raw, &servers) != nil || len(servers) != 1 {
		return errors.New("expected one legacy endpoint, use separate outbounds for balancing")
	}
	server, err := nativeObject(servers[0])
	if err != nil {
		return err
	}
	for _, key := range []string{"address", "port"} {
		if server[key] == nil || string(server[key]) == "null" {
			return errors.New("missing legacy endpoint address or port")
		}
	}
	// Only concrete flat endpoint fields are ambiguous. Keep unrelated
	// extensions and HTTP headers, and tolerate old null placeholders.
	for _, key := range []string{"address", "port", "level", "email", "id", "flow",
		"seed", "security", "experiments", "encryption", "reverse", "testpre",
		"testseed", "user", "pass", "password", "method"} {
		if value, ok := dst[key]; ok && string(value) != "null" {
			return errors.New("mixed flat and nested outbound settings")
		}
	}
	copyFields := func(from nativeFields, names ...string) {
		for _, name := range names {
			if value, ok := from[name]; ok {
				dst[name] = value
			}
		}
	}
	copyFields(server, "address", "port")
	switch protocol {
	case "trojan", "shadowsocks":
		if protocol == "trojan" && server["flow"] != nil && string(server["flow"]) != "null" && string(server["flow"]) != `""` {
			return errors.New("unsupported Trojan flow")
		}
		copyFields(server, "email", "level", "method", "password")
	default:
		var users []json.RawMessage
		if encoded := server["users"]; encoded != nil && json.Unmarshal(encoded, &users) != nil {
			return errors.New("invalid legacy outbound users")
		}
		needsUser := protocol == "vless" || protocol == "vmess"
		if len(users) > 1 || (needsUser && len(users) != 1) {
			return errors.New("invalid legacy outbound user count")
		}
		if len(users) == 0 {
			return nil
		}
		user, err := nativeObject(users[0])
		if err != nil {
			return err
		}
		copyFields(user, "email", "level")
		if needsUser {
			copyFields(user, "id", "flow", "seed", "security", "experiments", "encryption", "reverse", "testpre", "testseed")
		} else {
			var name, pass string
			if user["user"] != nil && json.Unmarshal(user["user"], &name) != nil ||
				user["pass"] != nil && json.Unmarshal(user["pass"], &pass) != nil || name == "" && pass != "" {
				return errors.New("invalid legacy proxy account")
			}
			copyFields(user, "user", "pass")
		}
	}
	return nil
}
