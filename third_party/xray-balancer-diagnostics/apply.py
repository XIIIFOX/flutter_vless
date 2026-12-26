"""Add the private selection observer to a disposable Xray 26.12.22 source copy."""

import hashlib
from pathlib import Path
import shutil


HERE = Path(__file__).resolve().parent
ROUTER = 'app/router/router.go'
RULE = 'app/router/config.go'
DISPATCHER = 'app/dispatcher/default.go'
CORE = 'core/xray.go'
HELPER = 'app/dispatcher/balancer_diagnostics.go'
CLI = 'main/native_balancer_cli.go'

UPSTREAM_SHA256 = {
    ROUTER: 'debf6a1b18d18bad553c4bfb00be236cd18cc6f88e8e76269de94820b13e5536',
    RULE: '67a3ed83b4da7d07e4eabe7188d1bc7fa894416c811497602e6c725aa296efaf',
    DISPATCHER: 'eefaedb918979a5d30d413d34219fbc7450814f628a11f14607bdd341fcea685',
    CORE: 'a6e45a1914c4480de40931e440762cc459e6ad7ea1681ae100c7d9d376d32ec2',
}


def apply(source, destination, *, routing, cli=False):
    for name, expected in UPSTREAM_SHA256.items():
        if hashlib.sha256((source / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Pinned balancer diagnostics source mismatch: ' + name)

    replacements = {
        RULE: [('Balancer  *Balancer\n', 'Balancer  *Balancer\n\tbalancerTag string\n')],
        ROUTER: [
            ('\t\t\trr.Balancer = brule\n', '\t\t\trr.Balancer = brule\n\t\t\trr.balancerTag = btag\n'),
            ('\treturn &Route{Context: ctx, outboundTag: tag, ruleTag: rule.RuleTag}, nil',
             '\tselected := &Route{Context: ctx, outboundTag: tag, ruleTag: rule.RuleTag}\n'
             '\tif rule.balancerTag != "" { selected.outboundGroupTags = []string{rule.balancerTag} }\n'
             '\treturn selected, nil'),
        ],
        # 26.12 constructs the dispatcher in Core and its Init no longer receives ctx.
        CORE: [('\t\tdispatch = new(dispatcher.DefaultDispatcher)\n',
                '\t\tdispatch = new(dispatcher.DefaultDispatcher)\n\t\tdispatch.BindBalancerObserver(ctx)\n')],
        DISPATCHER: [
            ('type DefaultDispatcher struct {\n', 'type DefaultDispatcher struct {\n\tbalancerObserver *balancerObserver\n'),
            ('\tvar handler outbound.Handler\n', '\tvar handler outbound.Handler\n\tvar selectedRoute balancerRoute\n'),
            ('\t\t\t\tisPickRoute = 2\n', '\t\t\t\tisPickRoute = 2\n\t\t\t\tselectedRoute = route\n'),
            ('\thandler.Dispatch(ctx, link)\n', '\td.balancerObserver.record(ctx, selectedRoute, handler.Tag())\n\thandler.Dispatch(ctx, link)\n'),
        ],
    }
    if routing:
        replacements[DISPATCHER].insert(-1, (
            '\t\t\tif handler == nil { interruptNativeRouting(link); return }\n',
            '\t\t\tif handler == nil { interruptNativeRouting(link); return }\n\t\t\tselectedRoute = route\n',
        ))
    patched = {}
    for name, changes in replacements.items():
        contents = (destination / name).read_text()
        for before, after in changes:
            if contents.count(before) != 1:
                raise ValueError('Pinned balancer diagnostics patch boundary mismatch: ' + name)
            contents = contents.replace(before, after)
        patched[name] = contents
    overlays = [HELPER, CLI] if cli else [HELPER]
    for name in overlays:
        path = destination / name
        if path.exists() or path.is_symlink():
            raise ValueError('Balancer diagnostics overlay already exists: ' + name)
    for name, contents in patched.items():
        (destination / name).write_text(contents)
    for name in overlays:
        shutil.copyfile(HERE / 'overlay' / name, destination / name)
