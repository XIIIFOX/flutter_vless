//go:build linux

// The ordinary Android service passes the protected local SOCKS credentials
// in a private file and sends the VPN descriptor once over a Unix socket.
package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"syscall"

	_ "github.com/xjasonlyu/tun2socks/v2/dns"
	"github.com/xjasonlyu/tun2socks/v2/engine"
)

var configName = regexp.MustCompile(`^tun-([0-9a-f]{8}-[0-9a-f]{3})[0-9a-f]-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.yaml$`)

func run(ctx context.Context, socket, config string) error {
	// Match XrayVPNService and SessionRuntimeFiles. Never remove an old path
	// or accept a descriptor intended for another session.
	dir := filepath.Dir(config)
	id := configName.FindStringSubmatch(filepath.Base(config))
	if id == nil || !filepath.IsAbs(dir) || socket != filepath.Join(dir, "fd-"+id[1]) {
		return errPrivate
	}
	parent, err := os.Lstat(dir)
	if err != nil || !parent.IsDir() || parent.Mode().Perm()&0002 != 0 {
		return errPrivate
	}
	policy, err := readPolicy(config)
	if err != nil {
		return err
	}
	fd, err := receiveOwnedFD(ctx, socket, parent, validateTUN)
	if err != nil {
		return err
	}
	// Preserve upstream TCP, UDP, MTU and logging defaults from the service.
	// The parent closes stdin at launch. Lifetime follows explicit termination.
	engine.Insert(&engine.Key{Device: fmt.Sprintf("fd://%d", fd), Proxy: policy.Proxy, MTU: policy.MTU, LogLevel: "error"})
	engine.Start()
	defer engine.Stop()
	<-ctx.Done()
	return nil
}

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if len(os.Args) != 5 || os.Args[1] != "-sock-path" || os.Args[3] != "-config" || run(ctx, os.Args[2], os.Args[4]) != nil {
		os.Exit(2)
	}
}
