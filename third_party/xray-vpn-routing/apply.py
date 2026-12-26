#!/usr/bin/env python3
"""Apply routing and shared lifetime fixes to a new disposable pinned Core copy."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
MANIFEST = json.loads((HERE / 'pin-manifest.json').read_text())
CLASSIC = HERE.parent / 'xray-native-dns'
H3_PATH = 'transport/internet/splithttp/dialer.go'
DARWIN_PATH = 'transport/internet/sockopt_darwin.go'
MANAGED_LIFETIME_PATCHES = (
    'xdrive_lifetime_patch',
    'geodata_lifetime_patch',
    'xhttp_listener_lifetime_patch',
    'ws_tls_lifetime_patch',
    'tcp_dns_lifetime_patch',
    'observatory_lifetime_patch',
)


def classic_input_paths():
    return [CLASSIC / 'classic_lifetime_patch.py', CLASSIC / 'pin-manifest.json',
            CLASSIC / 'overlay/app/dns/native_classic_lifetime.go',
            CLASSIC / 'overlay/app/dns/native_classic_lifetime_test.go']


def lifetime_input_paths():
    return [*classic_input_paths(), CLASSIC / 'h3_lifetime_patch.py', CLASSIC / 'darwin_interface_bind_patch.py',
            *managed_service_input_paths()]


def managed_service_modules():
    result = []
    for name in MANAGED_LIFETIME_PATCHES:
        spec = importlib.util.spec_from_file_location('routing_' + name, CLASSIC / (name + '.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result.append(module)
    return result


def managed_service_helpers():
    overlay = CLASSIC / 'overlay'
    paths = [overlay / 'main/native_services_cli.go',
             overlay / 'transport/internet/native_service_lifetime.go',
             overlay / 'transport/internet/xdrive/native_lifetime.go',
             overlay / 'transport/internet/websocket/native_ws_lifetime_test.go',
             overlay / 'app/dns/native_tcp_lifetime_test.go',
             overlay / 'app/observatory/native_probe_lifetime_test.go',
             *sorted((overlay / 'transport/internet/xdrive').glob('*_test.go')),
             *sorted((overlay / 'app/geodata').glob('native_*.go'))]
    core_test = overlay / 'core/native_managed_lifetime_test.go'
    if core_test.exists():
        paths.append(core_test)
    return paths


def managed_service_input_paths():
    return [*(CLASSIC / (name + '.py') for name in MANAGED_LIFETIME_PATCHES),
            *managed_service_helpers()]


def validate_managed_service_source(root):
    inputs = managed_service_input_paths()
    if any(path.is_symlink() or not path.is_file() for path in inputs):
        raise ValueError('Managed-service lifetime inputs must be real files')
    manifest = json.loads((CLASSIC / 'pin-manifest.json').read_text())
    if any(key not in manifest or key not in MANIFEST or manifest[key] != MANIFEST[key]
           for key in ('module', 'module_version', 'module_sum', 'core_commit')):
        raise ValueError('Managed-service lifetime and routing pins differ')
    for module in managed_service_modules():
        for name, digest in module.UPSTREAM_SHA256.items():
            path = root / name
            if manifest['upstream_sha256'].get(name) != digest or path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('Pinned managed-service source mismatch: ' + name)


def apply_managed_service_lifetimes(root):
    modules = managed_service_modules()
    allowed = {name for module in modules for name in module.UPSTREAM_SHA256}

    def replace(name, before, after):
        if name not in allowed:
            raise ValueError('Managed-service patch attempted an unrelated edit')
        path = root / name
        source = path.read_text()
        if source.count(before) != 1:
            raise ValueError('Pinned managed-service boundary mismatch: ' + name)
        path.write_text(source.replace(before, after))

    for module in modules:
        module.apply(root, replace)
    for helper in managed_service_helpers():
        relative = helper.relative_to(CLASSIC / 'overlay')
        target = root / relative
        if target.exists() or target.is_symlink():
            raise ValueError('Managed-service helper collision: ' + str(relative))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(helper, target)


def apply_classic_lifetime(root):
    """Only the family-neutral Classic lifetime patch, never strict DNS policy."""
    inputs = classic_input_paths()
    if any(path.is_symlink() or not path.is_file() for path in inputs):
        raise ValueError('Classic lifetime inputs must be real files')
    manifest = json.loads((CLASSIC / 'pin-manifest.json').read_text())
    if any(manifest[key] != MANIFEST[key] for key in ('module', 'module_version', 'module_sum', 'core_commit')):
        raise ValueError('Classic lifetime and routing Core pins differ')
    allowed = {'app/dns/dns.go', 'app/dns/nameserver_udp.go', 'app/routing/udp.go'}
    for name in allowed:
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != manifest['upstream_sha256'][name]:
            raise ValueError('Pinned Classic lifetime source mismatch: ' + name)
    def replace(name, before, after):
        if name not in allowed:
            raise ValueError('Classic lifetime attempted an unrelated edit')
        path = root / name
        source = path.read_text()
        if source.count(before) != 1:
            raise ValueError('Pinned Classic replacement mismatch: ' + name)
        path.write_text(source.replace(before, after))
    spec = importlib.util.spec_from_file_location('routing_classic_lifetime', CLASSIC / 'classic_lifetime_patch.py')
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    patch.apply(root, replace)
    for helper in inputs[2:]:
        target = root / 'app/dns' / helper.name
        if target.exists() or target.is_symlink():
            raise ValueError('Classic lifetime helper collision')
        shutil.copyfile(helper, target)


def validate_h3_lifetime_source(root):
    """Read-only H3 pin preflight, before creating or changing a Core copy."""
    inputs = [CLASSIC / 'h3_lifetime_patch.py', CLASSIC / 'pin-manifest.json']
    if any(path.is_symlink() or not path.is_file() for path in inputs):
        raise ValueError('H3 lifetime inputs must be real files')
    manifest = json.loads(inputs[1].read_text())
    if any(manifest[key] != MANIFEST[key] for key in ('module', 'module_version', 'module_sum', 'core_commit')):
        raise ValueError('H3 lifetime and routing Core pins differ')
    path = root / H3_PATH
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != manifest['upstream_sha256'][H3_PATH]:
        raise ValueError('Pinned H3 lifetime source mismatch: ' + H3_PATH)
    return inputs[0]


def apply_h3_lifetime(root):
    """Only dial-owned H3 cleanup; no strict DNS or routing policy changes."""
    patch_path = validate_h3_lifetime_source(root)
    path = root / H3_PATH

    def replace(name, before, after):
        if name != H3_PATH:
            raise ValueError('H3 lifetime attempted an unrelated edit')
        source = path.read_text()
        if source.count(before) != 1:
            raise ValueError('Pinned H3 replacement mismatch: ' + name)
        path.write_text(source.replace(before, after))

    spec = importlib.util.spec_from_file_location('routing_h3_lifetime', patch_path)
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    patch.apply(root, replace)


def validate_darwin_interface_source(root):
    """Check binding patch and upstream before creating a disposable copy."""
    inputs = [CLASSIC / 'darwin_interface_bind_patch.py', CLASSIC / 'pin-manifest.json']
    if any(path.is_symlink() or not path.is_file() for path in inputs):
        raise ValueError('Darwin interface inputs must be real files')
    manifest = json.loads(inputs[1].read_text())
    if any(manifest[key] != MANIFEST[key] for key in ('module', 'module_version', 'module_sum', 'core_commit')):
        raise ValueError('Darwin interface and routing Core pins differ')
    path = root / DARWIN_PATH
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != manifest['upstream_sha256'][DARWIN_PATH]:
        raise ValueError('Pinned Darwin interface source mismatch: ' + DARWIN_PATH)
    return inputs[0]


def apply_darwin_interface(root):
    patch_path = validate_darwin_interface_source(root)
    def replace(name, before, after):
        if name != DARWIN_PATH:
            raise ValueError('Darwin interface attempted an unrelated edit')
        path = root / name
        source = path.read_text()
        if source.count(before) != 1:
            raise ValueError('Pinned Darwin interface replacement mismatch')
        path.write_text(source.replace(before, after))
    spec = importlib.util.spec_from_file_location('routing_darwin_interface', patch_path)
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    patch.apply(root, replace)


def copy_and_apply_classic(source, destination, *, go='go', caches=None):
    return copy_and_apply(source, destination, go=go, caches=caches, routing=False, h3=False, darwin_binding=False, managed_services=False)


def copy_and_apply_lifetimes(source, destination, *, go='go', caches=None, routing=False, h3=True, darwin_binding=True):
    return copy_and_apply(source, destination, go=go, caches=caches, routing=routing, h3=h3, darwin_binding=darwin_binding)


def copy_and_apply(source, destination, *, go='go', caches=None, routing=True, h3=True, darwin_binding=True, managed_services=True):
    source, destination = Path(source).resolve(), Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError('Destination must be new')
    if caches is None:
        caches = [Path(os.environ['GOMODCACHE'])] if os.environ.get('GOMODCACHE') else []
        result = subprocess.run([go, 'env', 'GOMODCACHE'], env=dict(os.environ, GOTOOLCHAIN='local'), capture_output=True, text=True, check=True, timeout=15)
        caches.append(Path(result.stdout.strip()))
    resolved = destination.resolve()
    if resolved == source or source in resolved.parents:
        raise ValueError('Destination must be outside source')
    if any(resolved == Path(cache).resolve() or Path(cache).resolve() in resolved.parents for cache in caches):
        raise ValueError('Destination must be outside module caches')
    if any(resolved.parts[i:i+2] == ('pkg', 'mod') for i in range(len(resolved.parts)-1)):
        raise ValueError('Destination must be outside module caches')
    if any(path.is_symlink() for path in source.rglob('*')):
        raise ValueError('Source symlinks are not supported')
    for relative, expected in MANIFEST['upstream_sha256'].items():
        if hashlib.sha256((source / relative).read_bytes()).hexdigest() != expected:
            raise ValueError('Pinned source mismatch: ' + relative)
    if h3:
        validate_h3_lifetime_source(source)
    if darwin_binding:
        validate_darwin_interface_source(source)
    if managed_services:
        validate_managed_service_source(source)
    # Validate every replacement before copying; no source or cache mutation.
    replacements = patches() if routing else []
    for relative, before, _ in replacements:
        if (source / relative).read_text().count(before) != 1:
            raise ValueError('Pinned replacement mismatch: ' + relative)
    overlays = sorted((HERE / 'overlay').rglob('*.go')) if routing else []
    for overlay in overlays:
        if (source / overlay.relative_to(HERE / 'overlay')).exists():
            raise ValueError('Overlay path already exists')
    shutil.copytree(source, destination)
    for path in [destination, *destination.rglob('*')]:
        path.chmod(path.stat().st_mode | 0o200)
    for relative, before, after in replacements:
        path = destination / relative
        path.write_text(path.read_text().replace(before, after))
    for overlay in overlays:
        target = destination / overlay.relative_to(HERE / 'overlay')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(overlay, target)
    apply_classic_lifetime(destination)
    if h3:
        apply_h3_lifetime(destination)
    if darwin_binding:
        apply_darwin_interface(destination)
    if managed_services:
        apply_managed_service_lifetimes(destination)
    return destination


def patches():
    dispatcher = 'app/dispatcher/default.go'
    return [
        ('infra/conf/xray.go', '''	rawConfig, err := outboundConfigLoader.LoadWithID(settings, c.Protocol)
	if err != nil {
		return nil, errors.New("failed to load outbound detour config for protocol ", c.Protocol).Base(err)
	}
	if c.LegacyMux != nil {
		errors.LogWarning(context.Background(), `The legacy "mux" setting is ignored. To enable Multiplex for VLESS or VMess outbounds, use "settings.multiplex". If Multiplex is disabled, Xray will use ordinary outbound connections.`)
	}
''', '''	settings, err := nativeOutboundSettings(c.Protocol, settings, c.LegacyMux)
	if err != nil { return nil, errors.New("invalid outbound settings").Base(err) }
	rawConfig, err := outboundConfigLoader.LoadWithID(settings, c.Protocol)
	if err != nil {
		return nil, errors.New("failed to load outbound detour config for protocol ", c.Protocol).Base(err)
	}
'''),
        # These failures occur before an instance exists. The optional
        # routing grant is already live and must not survive a bad config.
        ('core/xray.go', 'if err := platform.ReloadEnvSettings(); err != nil {',
         'if err := platform.ReloadEnvSettings(); err != nil {\n\t\tnativeRoutingConstructionFailed(ctx, nil)'),
        ('core/xray.go', 'apps, err := decodeApps(config)\n\tif err != nil {',
         'apps, err := decodeApps(config)\n\tif err != nil {\n\t\tnativeRoutingConstructionFailed(ctx, nil)'),
        ('core/xray.go', 'if err := initInstanceWithConfig(s, apps, config); err != nil {',
         'if err := initInstanceWithConfig(s, apps, config); err != nil {\n\t\tnativeRoutingConstructionFailed(ctx, nil)'),
        ('core/runtime/instance.go', 'return context.WithValue(ctx, instanceKey{}, instance)',
         'return context.WithValue(routing.WithNativeRoutingInstance(ctx, instance), instanceKey{}, instance)'),
        ('core/xray.go', '\t\tdispatch = new(dispatcher.DefaultDispatcher)\n',
         '\t\tdispatch = new(dispatcher.DefaultDispatcher)\n\t\tif err := dispatch.BindNativeVPNRouting(ctx); err != nil { return err }\n'),
        (dispatcher, 'type DefaultDispatcher struct {\n', 'type DefaultDispatcher struct {\n\tnativeRouting *nativeRoutingDispatcher\n'),
        (dispatcher, 'func (*DefaultDispatcher) Start() error {\n\treturn nil\n}', 'func (d *DefaultDispatcher) Start() error {\n\treturn d.nativeStart()\n}'),
        (dispatcher, 'func (*DefaultDispatcher) Close() error { return nil }', 'func (d *DefaultDispatcher) Close() error { return d.nativeClose() }'),
        (dispatcher, 'func (d *DefaultDispatcher) routedDispatch(ctx context.Context, link *buf.Link, destination net.Destination) {', '''func (d *DefaultDispatcher) routedDispatch(ctx context.Context, link *buf.Link, destination net.Destination) {
	routed, release, nativeErr := d.nativeBeginRoute(ctx, link)
	if nativeErr != nil { interruptNativeRouting(link); return }
	defer release()
	ctx = routed'''),
        (dispatcher, '\tif forcedOutboundTag := session.GetForcedOutboundTagFromContext(ctx); forcedOutboundTag != "" {', '''	if route, kind, handled, err := d.nativePickRoute(ctx, routingLink); handled {
		if err != nil { interruptNativeRouting(link); return }
		ctx = consumeNativeForcedOutbound(ctx)
		isPickRoute = kind
		if route != nil {
			handler = d.ohm.GetHandler(route.GetOutboundTag())
			if handler == nil { interruptNativeRouting(link); return }
		}
	} else if forcedOutboundTag := session.GetForcedOutboundTagFromContext(ctx); forcedOutboundTag != "" {'''),
        (dispatcher, '\thandler.Dispatch(ctx, link)\n}', '''	if d.nativeRouting != nil {
		if _, _, err := d.nativeDecision(ctx); err != nil || ctx.Err() != nil { interruptNativeRouting(link); return }
	}
	handler.Dispatch(ctx, link)
}'''),
        ('app/proxyman/inbound/inbound.go', 'config.ProxySettings, pm, sm, dispatcher, create)',
         'config.ProxySettings, pm, sm, dispatcher, create, config)'),
        ('app/proxyman/inbound/always.go', '"github.com/xtls/xray-core/common/serial"',
         '"github.com/xtls/xray-core/common/serial"\n\t"github.com/xtls/xray-core/core/configpb"'),
        ('app/proxyman/inbound/always.go', 'create CreateProxy) (*AlwaysOnInboundHandler, error)',
         'create CreateProxy, nativeConfig ...*configpb.InboundHandlerConfig) (*AlwaysOnInboundHandler, error)'),
        ('app/proxyman/inbound/always.go', '\th.closeOnce = sync.OnceValue(h.closeResources)', '''	if len(nativeConfig) == 1 {
		if err := bindNativeRoutingInput(ctx, nativeConfig[0], h); err != nil { return fail(err) }
	}
	h.closeOnce = sync.OnceValue(h.closeResources)'''),
        ('app/proxyman/inbound/always.go', '\tvar errs []error\n\tfor _, worker := range h.workers {',
         '\tif proxy, ok := h.Proxy.(*nativeRoutingInboundProxy); ok { _ = proxy.input.Close() }\n\tvar errs []error\n\tfor _, worker := range h.workers {'),
        ('proxy/vless/multiplex/client.go', '"github.com/xtls/xray-core/proxy"',
         '"github.com/xtls/xray-core/proxy"\n\t"github.com/xtls/xray-core/app/routing"'),
        # New Multiplex.Dispatch waits for the child to seal, including
        # cancellation. Never release a route while holding its parent's lock.
        ('proxy/vless/multiplex/client.go', '\ts := NewSession(ctx, link)', '''	release, err := routing.RetainNativeRoutingRoute(ctx)
	if err != nil { return err }
	defer release()
	s := NewSession(ctx, link)'''),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--destination', required=True, type=Path)
    parser.add_argument('--go', default='go')
    args = parser.parse_args()
    try:
        copy_and_apply(args.source, args.destination, go=args.go)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, str(error) + '\n')


if __name__ == '__main__':
    main()
