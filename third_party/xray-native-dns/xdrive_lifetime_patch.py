"""Pinned XDRIVE S3/Drive ownership; apply only to a disposable Core copy.

The caller validates upstream SHA-256 entries before composing patches. Every
replacement is also preflighted before the first mutation. No cloud requests,
Core execution, module-cache edits or protobuf changes happen in this helper.
"""

PATHS = (
    'core/xray.go', 'transport/internet/xdrive/xdrive.go',
    'transport/internet/xdrive/client.go', 'transport/internet/xdrive/drive.go',
    'transport/internet/xdrive/template.go',
    'transport/internet/xdrive/s3.go', 'transport/internet/xdrive/storage.go',
)


UPSTREAM_SHA256 = {
    'core/xray.go': 'a6e45a1914c4480de40931e440762cc459e6ad7ea1681ae100c7d9d376d32ec2',
    'transport/internet/xdrive/xdrive.go': '8e3749f86afc44334042d5a36526f7d9072bfd443e568f471fce12bb4819e228',
    'transport/internet/xdrive/client.go': 'ad0e42dd6997cf7863e0d2dc0f66939d6490f45c8931f3c5e34d1d7c9a2f2db9',
    'transport/internet/xdrive/drive.go': '7fb85a9aae8d016133e647e73035952a5a71a66b85bfed03b85e7ddfd9f6fe02',
    'transport/internet/xdrive/template.go': 'd6372134d97ef089b296d54923658faf54593f940a7d74a7f890d5c02a7c9c7c',
    'transport/internet/xdrive/s3.go': 'c0d83c11b356f49ed1f925810e2a9c38f9bf6106a98f428e67930368e3317bc5',
    'transport/internet/xdrive/storage.go': 'e51f709dd0810ea30d873556a7607764f6dbe7d179be0aadd014aae8112263d5',
}


def replacements():
    base = 'transport/internet/xdrive/'
    # v26.12 owns the per-session leases, joins the listener, closes QUIC's
    # packet socket before the transport and cancels Instance.Ctx on failure.
    # Scope long-lived pools to that instance, retaining those upstream paths.
    edits = [
        ('core/xray.go', 's := xruntime.NewInstance(ctx)', """s := xruntime.NewInstance(ctx)
	var services *internet.NativeServiceLifetime
	s.Ctx, services = internet.ContextWithNativeServiceLifetime(s.Ctx)
	s.AddComponents(services)"""),
        (base+'xdrive.go', 'func Dial(ctx context.Context,', 'func NativeLifetimeCapability() int64 { return 2 }\n\nfunc Dial(ctx context.Context,'),
        # Native VPN bootstrap pins the cloud service URL(s), or an explicit
        # streamSettings.address front. The logical VLESS endpoint is neither.
        (base+'xdrive.go', """// Template requests use the host from each URL unless a front is configured.
	if config.Service != "template" && streamSettings.Destination == nil && dest.Address != nil {
		streamSettings = new(*streamSettings)
		streamSettings.Destination = new(net.TCPDestination(dest.Address, dest.Port))
	}""", """// S3 and Google Drive use each request URL unless a physical front
	// was explicitly configured. Never substitute a logical VLESS target."""),
        (base+'xdrive.go', 'root, err := newStorage(streamSettings, config)', 'root, err := newNativeStorage(ctx, streamSettings, config)'),
        (base+'xdrive.go', 'storage, err := newStorage(streamSettings, config)', 'storage, err := newNativeStorage(ctx, streamSettings, config)'),
        (base+'xdrive.go', 'connCtx, cancelConn := xctx.ContextWithParents(context.WithoutCancel(ctx), streamSettings.FinalMask.OwnerCtx)',
         """maskCtx, releaseMask := xctx.ContextWithParents(context.WithoutCancel(ctx), streamSettings.FinalMask.OwnerCtx)
	connCtx, releaseOwner := nativeWorkerContext(maskCtx)
	cancelConn := func() { releaseOwner(); releaseMask() }""", 2),
        (base+'xdrive.go', 'listenerCtx, cancel := context.WithCancel(ctx)', 'listenerCtx, cancel := nativeWorkerContext(ctx)'),
        (base+'storage.go', 'if config.Service != "local" &&', 'if len(lifetime) == 0 && config.Service != "local" &&'),
        (base+'client.go', 'newClient func(context.Context) *http.Client) *connPool {',
         'newClient func(context.Context) *http.Client, lifetime ...context.Context) *connPool {'),
        (base+'client.go', 'ctx, cancel := context.WithCancel(context.Background())', 'ctx, cancel := context.WithCancel(nativeLifetimeContext(lifetime))'),
        (base+'client.go', 'alive := t.watch(ctx, cancel)', """if t.ctx != nil && t.ctx.Err() != nil {
		cancel(t.ctx.Err())
		release()
		if r.Body != nil { _ = r.Body.Close() }
		return nil, t.ctx.Err()
	}
	stop := func() bool { return false }
	if t.ctx != nil { stop = context.AfterFunc(t.ctx, func() { cancel(t.ctx.Err()) }) }
	alive := t.watch(ctx, cancel)"""),
        (base+'client.go', 'defer cancel(nil)', 'defer cancel(nil)\n\t\tdefer stop()'),
        (base+'drive.go', 'newConnPool(config.Xmux, [laneCount]int32{0, 0, mediaConns}[i], client)',
         'newConnPool(config.Xmux, [laneCount]int32{0, 0, mediaConns}[i], client, lifetime...)'),
        (base+'drive.go', 'type driveShared struct {', 'type driveShared struct {\n\tnativeContext context.Context'),
        (base+'drive.go', 's := &driveStorage{driveShared: &driveShared{', 's := &driveStorage{driveShared: &driveShared{\n\t\tnativeContext: nativeLifetimeContext(lifetime),'),
        (base+'drive.go', 'if err := s.refreshToken(ctx, &token); err != nil {', """refresh := ctx
	if s.nativeContext != nil && s.nativeContext.Done() != nil {
		// OAuth is shared by all session leases. A single waiter cannot
		// cancel the refresh for the others; Core shutdown still can.
		refresh = s.nativeContext
	}
	if err := s.refreshToken(refresh, &token); err != nil {"""),
        (base+'s3.go', 'newConnPool(c.Xmux, 0, newClient)', 'newConnPool(c.Xmux, 0, newClient, lifetime...)'),
        (base+'s3.go', 'newClient(context.Background())', 'newClient(nativeLifetimeContext(lifetime))'),
        (base+'template.go', 'newServiceClient(context.Background(), h1Hosts', 'newServiceClient(nativeLifetimeContext(lifetime), h1Hosts'),
        (base+'template.go', '}),\n\t\t\ttmpl:', '}, lifetime...),\n\t\t\ttmpl:'),
    ]
    for file, method, args, result in (
        ('storage', 'newStorage', 'streamSettings *internet.MemoryStreamConfig, config *Config', 'storageOwner'),
        ('drive', 'newDriveStorage', 'settings *internet.MemoryStreamConfig, config *Config', 'driveStorage'),
        ('s3', 'newS3Storage', 'streamSettings *internet.MemoryStreamConfig, c *Config', 's3Storage'),
        ('template', 'newTemplateStorage', 'streamSettings *internet.MemoryStreamConfig, config *Config', 'templateStorage'),
    ):
        before = f'func {method}({args}) (*{result}, error) {{'
        edits.append((base + file + '.go', before, before.replace(args, args + ', lifetime ...context.Context')))
        if file != 'storage':
            edits.append((base+'storage.go', method + '(streamSettings, config)', method + '(streamSettings, config, lifetime...)'))
    for file, method in [('drive', 'accessToken'), ('drive', 'requestAttempts'), ('s3', 'do'), ('template', 'do')]:
        owner = {'drive': 's.nativeContext', 's3': 's.conns.ctx', 'template': 's.conns.ctx'}[file]
        before = {
            'accessToken': 'func (s *driveStorage) accessToken(ctx context.Context) (*driveToken, error) {',
            'requestAttempts': 'func (s *driveStorage) requestAttempts(ctx context.Context, lane driveLane, method, target, contentType string, body []byte, limit int64, clock *driveClock, attempts int) (data []byte, err error) {',
            'do': ('func (s *s3Storage) do(ctx context.Context, method, key string, query url.Values, body []byte) (int, []byte, error) {' if file == 's3' else
                   'func (s *templateStorage) do(ctx context.Context, op *opTemplate, vars map[string]string, body []byte) (int, []byte, error) {'),
        }[method]
        edits.append((base+file+'.go', before, before + f'\n\tctx, releaseOwner := nativeOperationContext(ctx, {owner})\n\tdefer releaseOwner()'))
    return edits


def apply(root, replace):
    edits = replacements()
    for item in edits:
        path, before, _ = item[:3]
        expected = item[3] if len(item) == 4 else 1
        candidate = root / path
        if candidate.is_symlink() or candidate.read_text().count(before) != expected:
            raise ValueError('Pinned XDRIVE lifetime boundary changed: ' + path)
    for item in edits:
        path, before, after = item[:3]
        if len(item) == 4:
            # Both production call sites are intentionally one atomic edit.
            candidate = root / path
            source = candidate.read_text()
            replace(path, source, source.replace(before, after))
        else:
            replace(path, before, after)
