package socks

func (s *ServerConfig) NativeRoutingUser() (string, bool) {
	if s != nil && s.AuthType == AuthType_PASSWORD && len(s.Accounts) == 1 {
		for user, password := range s.Accounts {
			return user, user != "" && password != ""
		}
	}
	return "", false
}
