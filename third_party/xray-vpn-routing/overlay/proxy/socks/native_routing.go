package socks

import "github.com/xtls/xray-core/app/routing"

func (s *ServerConfig) NativeRoutingUser() (string, bool) {
	if s == nil {
		return "", false
	}
	return routing.NativeRoutingSOCKSUser(s.AuthType == AuthType_PASSWORD, s.Accounts)
}
