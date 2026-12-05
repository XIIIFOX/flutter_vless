#!/usr/bin/env python3
"""File-only command mocks for the opt-in Android routing CLI builder."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'v1.260327.1-0.20261029083850-0afec66085a8'
CORE = 'github.com/xtls/xray-core'
MOBILE = 'github.com/EbrahimTahernejad/xray-mobile'
SUM = 'h1:fixture-core='
TAGS = 'flutter_vless_vpn_routing_cli,flutter_vless_vpn_routing,flutter_vless_managed_service_lifetimes'
BALANCER_TAGS = 'flutter_vless_balancer_diagnostics_cli,flutter_vless_balancer_diagnostics'
TRANSPORT_LIFETIME_INPUTS = (
    'ws_tls_lifetime_patch.py', 'tcp_dns_lifetime_patch.py',
    'observatory_lifetime_patch.py',
    'overlay/transport/internet/websocket/native_ws_lifetime_test.go',
    'overlay/app/dns/native_tcp_lifetime_test.go',
    'overlay/app/observatory/native_probe_lifetime_test.go',
)

GO = r'''
import json,os,pathlib,sys
p=pathlib.Path;a=sys.argv[1:];cwd=p.cwd()
with open(os.environ['CALLS'],'a') as f:f.write(json.dumps({'tool':'go','args':a,'cwd':str(cwd),'arch':os.getenv('GOARCH'),'cc':os.getenv('CC'),'ldflags':os.getenv('LDFLAGS')})+'\n')
if a[:2]==['mod','download']:
 print(json.dumps({'Path':'github.com/xtls/xray-core','Version':os.environ.get('PIN_VERSION',os.environ['VERSION']),'Sum':os.environ.get('PIN_SUM',os.environ['SUM']),'Dir':os.environ['FAKE_CORE']}))
elif a==['env','GOMODCACHE']:
 print(str(p(os.environ['FAKE_CORE']).parent))
elif a[:2]==['mod','edit']:
 with (cwd/'go.mod').open('a') as f:
  for v in a[2:]:
   if v.startswith('-require='):f.write('\nrequire '+v.split('=',1)[1].replace('@',' ')+'\n')
   elif v.startswith('-replace='):f.write('\nreplace '+v.split('=',1)[1].replace('=',' => ',1)+'\n')
   else:raise SystemExit('unexpected edit')
elif a[:2]==['list','-m'] or a and a[0]=='list' and '-m' in a:
 module=a[-1];data={'Path':module,'Version':'v0.0.0' if module==os.environ['MOBILE'] else os.environ['VERSION']}
 for line in (cwd/'go.mod').read_text().splitlines():
  if line.startswith('replace '+module+' => '):data['Replace']={'Dir':line.split(' => ',1)[1]}
 if os.environ.get('WRONG_SELECTION'):data['Replace']={'Dir':'/wrong-copy'}
 print(json.dumps(data))
elif a and a[0]=='list':
 if os.environ.get('GRAPH_FAIL_STAGE')==cwd.name:
  print(os.environ['GRAPH_STDERR'],file=sys.stderr)
  raise SystemExit(int(os.environ.get('GRAPH_EXIT','1')))
 if os.environ.get('GRAPH_FAIL'):print('go: updates to go.mod needed; to update it:\n\tgo mod tidy');raise SystemExit(1)
elif a and a[0]=='build':
 if os.environ.get('EXPECT_ROUTING'):
  assert (cwd/'routing-applied').is_file() and (cwd/'protect-applied').is_file()
  assert (cwd/'go.mod').read_text().count('require '+os.environ['MOBILE']+' v0.0.0')==1
 output=p(a[a.index('-o')+1]);output.parent.mkdir(parents=True,exist_ok=True);output.write_bytes(b'inert fake ELF')
 if os.environ.get('MUTATE_INPUT'):p(os.environ['MUTATE_INPUT']).write_text('mock mutation')
 if os.environ.get('MUTATE_COPY'):(cwd/'routing-applied').write_text('changed copy')
else:raise SystemExit('unexpected go command')
'''

PROTECT = r'''
import pathlib,json,os,sys
root=pathlib.Path(sys.argv[1])
with open(os.environ['CALLS'],'a') as f:f.write(json.dumps({'tool':'protect','root':str(root)})+'\n')
if os.environ.get('EXPECT_ROUTING'):assert (root/'routing-applied').is_file()
assert 'replace ' not in (root/'go.mod').read_text()
if os.environ.get('PROTECT_FAIL'):raise SystemExit(1)
(root/'protect-applied').write_text('H/P/D')
'''

ROUTING = r'''
import pathlib,shutil,json,os
def copy_and_apply(source,destination,**kwargs):
 source,destination=pathlib.Path(source),pathlib.Path(destination)
 with open(os.environ['CALLS'],'a') as f:f.write(json.dumps({'tool':'routing','source':str(source),'root':str(destination)})+'\n')
 assert not destination.exists()
 assert 'replace ' not in (source/'go.mod').read_text()
 shutil.copytree(source,destination);(destination/'routing-applied').write_text('routing');(destination/'h3-applied').write_text('h3')
 return destination
def copy_and_apply_classic(source,destination,**kwargs):
 destination=copy_and_apply(source,destination,**kwargs)
 (destination/'h3-applied').unlink()
 (destination/'classic-applied').write_text('classic')
 return destination
def copy_and_apply_lifetimes(source,destination,**kwargs):
 assert kwargs.get('routing',False) is False
 destination=copy_and_apply(source,destination,**kwargs)
 (destination/'classic-applied').write_text('classic')
 return destination
'''


def tree(directory):
    return {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in directory.rglob('*') if p.is_file()}


class AndroidRoutingBuilderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        android = self.root/'packages/flutter_vless_android/android'
        protect = android/'xray-protect';protect.mkdir(parents=True)
        self.script = android/'build_xray.sh'
        shutil.copyfile(ROOT/'packages/flutter_vless_android/android/build_xray.sh', self.script)
        (protect/'apply.py').write_text(PROTECT)
        (protect/'protect.go').write_text('package androidprotect\n')
        (protect/'main_android.go').write_text('package main\n')
        self.mobile = self.root/'third_party/xray-mobile';(self.mobile/'nativecli').mkdir(parents=True)
        (self.mobile/'go.mod').write_text('module '+MOBILE+'\nrequire '+CORE+' '+VERSION+'\n')
        (self.mobile/'go.sum').write_text(CORE+' '+VERSION+' '+SUM+'\n')
        (self.mobile/'mobile.go').write_text('package XRay\n')
        (self.mobile/'nativecli/nativecli.go').write_text('package nativecli\n')
        capability = self.root/'third_party/xray-vpn-routing';(capability/'overlay/main').mkdir(parents=True)
        (capability/'overlay/main/native_routing_cli.go').write_text('package main\n')
        (capability/'pin-manifest.json').write_text(json.dumps({'module':CORE,'module_version':VERSION,'module_sum':SUM,'core_commit':'0afec66085a8','capability':'native-vpn-routing-source-preview-v1'}))
        (capability/'apply.py').write_text(ROUTING)
        balancer = self.root/'third_party/xray-balancer-diagnostics'
        (balancer/'overlay/main').mkdir(parents=True)
        (balancer/'overlay/main/native_balancer_cli.go').write_text('package main\n')
        (balancer/'apply.py').write_text('''
def apply(source, destination, *, routing, cli):
 assert cli and (destination/'protect-applied').is_file()
 assert 'replace ' not in (destination/'go.mod').read_text()
 (destination/'balancer-applied').write_text('routing' if routing else 'classic')
''')
        classic=self.root/'third_party/xray-native-dns';(classic/'overlay/app/dns').mkdir(parents=True)
        for name in ('classic_lifetime_patch.py', 'h3_lifetime_patch.py', 'darwin_interface_bind_patch.py',
                     'xdrive_lifetime_patch.py', 'geodata_lifetime_patch.py', 'xhttp_listener_lifetime_patch.py',
                     'pin-manifest.json', 'overlay/main/native_services_cli.go',
                     'overlay/transport/internet/xdrive/native_lifetime.go', 'overlay/transport/internet/native_service_lifetime.go',
                     'overlay/app/dns/native_classic_lifetime.go', 'overlay/app/dns/native_classic_lifetime_test.go',
                     *TRANSPORT_LIFETIME_INPUTS):
            (classic/name).parent.mkdir(parents=True,exist_ok=True)
            (classic/name).write_text('shared classic fixture')
        self.cache = self.root/'module-cache/Core';self.cache.mkdir(parents=True)
        (self.cache/'go.mod').write_text('module '+CORE+'\n')
        (self.cache/'go.sum').write_text('fixture sums\n')
        hub = self.cache/'transport/internet/splithttp/hub.go'; hub.parent.mkdir(parents=True, exist_ok=True); hub.write_text('synthetic XHTTP listener source')
        self.bin = self.root/'bin';self.bin.mkdir()
        go = self.bin/'go';go.write_text('#!'+sys.executable+'\n'+GO);go.chmod(0o755)
        self.ndk = self.root/'ndk'
        for host in ['darwin-x86_64','linux-x86_64']:
            b=self.ndk/'toolchains/llvm/prebuilt'/host/'bin';b.mkdir(parents=True)
            for target in ['aarch64-linux-android21','armv7a-linux-androideabi21','i686-linux-android21','x86_64-linux-android21']:
                (b/(target+'-clang')).write_text('inert compiler marker')
        self.calls = self.root/'calls.jsonl';self.output=self.root/'output with spaces'
        self.environment = dict(os.environ,PATH=str(self.bin)+os.pathsep+os.environ['PATH'],CALLS=str(self.calls),
                                VERSION=VERSION,SUM=SUM,MOBILE=MOBILE,FAKE_CORE=str(self.cache),
                                ANDROID_NDK_HOME=str(self.ndk),TARGET_DIR=str(self.output))
        self.environment.pop('XRAY_NATIVE_ROUTING',None)
        self.environment.pop('XRAY_BALANCER_DIAGNOSTICS',None)

    def run_builder(self, *, routing=False, **extra):
        env=dict(self.environment,**({'XRAY_NATIVE_ROUTING':'1','EXPECT_ROUTING':'1'} if routing else {}),**extra)
        return subprocess.run(['bash',str(self.script)],env=env,capture_output=True,text=True,timeout=20)

    def recorded(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def receipt(self):
        paths=list(self.output.glob('routing-preview-*.json'))
        self.assertEqual(len(paths),1)
        return json.loads(paths[0].read_text())

    def test_default_preserves_four_abis_flags_protect_and_no_routing(self):
        cache=tree(self.cache);result=self.run_builder()
        self.assertEqual(result.returncode,0,result.stderr)
        calls=self.recorded();builds=[c for c in calls if c['tool']=='go' and c['args'][0]=='build']
        self.assertEqual([c['arch'] for c in builds],['arm64','arm','386','amd64'])
        for c in builds:
            self.assertFalse(any(a.startswith('-tags') for a in c['args']))
            self.assertIn('-buildmode=pie',c['args']);self.assertIn('-Wl,-z,max-page-size=16384',c['ldflags'])
            self.assertEqual(Path(c['args'][c['args'].index('-o')+1]).name,'libxray.so')
        self.assertEqual(len([c for c in calls if c['tool']=='routing']),1)
        self.assertTrue(all((Path(c['cwd'])/'classic-applied').is_file() for c in builds))
        self.assertTrue(all((Path(c['cwd'])/'h3-applied').is_file() for c in builds))
        self.assertFalse(list(self.output.glob('routing-preview-*.json')));self.assertEqual(tree(self.cache),cache)
        receipts=list(self.output.glob('classic-preview-*.json'));self.assertEqual(len(receipts),1)
        receipt=json.loads(receipts[0].read_text())
        self.assertTrue(receipt['classic_dns_lifetime_applied'])
        self.assert_lifetime_receipt(receipt)
        self.assertEqual(receipt['routing_capability_expected'],0)
        self.assertTrue(receipt['module_cache_source_unchanged'] and receipt['copies_unchanged'])

    def test_optin_composes_before_edits_and_uses_readonly_local_graph(self):
        original,cache=tree(self.mobile),tree(self.cache)
        result=self.run_builder(routing=True);self.assertEqual(result.returncode,0,result.stderr)
        calls=self.recorded();tools=[c['tool'] for c in calls]
        self.assertLess(tools.index('routing'),tools.index('protect'))
        edits=[i for i,c in enumerate(calls) if c['tool']=='go' and c['args'][:2]==['mod','edit']]
        self.assertTrue(edits);self.assertLess(tools.index('protect'),min(edits))
        builds=[c for c in calls if c['tool']=='go' and c['args'][0]=='build']
        self.assertEqual(len(builds),4)
        for c in builds:
            self.assertIn('-tags='+TAGS,c['args']);self.assertIn('-mod=readonly',c['args'])
            self.assertNotEqual(Path(c['cwd']),self.cache)
        self.assertFalse(any(c['tool']=='go' and c['args'][:2]==['mod','tidy'] for c in calls))
        receipt=self.receipt();self.assertTrue(receipt['success'])
        self.assertFalse(receipt['runtime_executed'] or receipt['published'])
        self.assertEqual(receipt['routing_tags'],TAGS.split(','))
        self.assertTrue(receipt['source_unchanged'] and receipt['module_cache_source_unchanged'] and receipt['copies_unchanged'])
        self.assertEqual(len(receipt['artifacts_sha256']),4)
        self.assertEqual(tree(self.mobile),original);self.assertEqual(tree(self.cache),cache)
        self.assertIn('third_party/xray-native-dns/classic_lifetime_patch.py',receipt['source_sha256'])
        self.assert_lifetime_receipt(receipt)
        self.assertTrue(all((Path(c['cwd'])/'h3-applied').is_file() for c in builds))

    def assert_lifetime_receipt(self, receipt):
        key = 'third_party/xray-native-dns/h3_lifetime_patch.py'
        self.assertIs(receipt['h3_lifetime_applied'], True)
        self.assertEqual(receipt['lifetime_patch_scope'], ['classic_dns', 'xhttp_h3_dial', 'xdrive_services', 'geodata_updater', 'xhttp_h2_listener_cleanup'])
        self.assertEqual(receipt['h3_lifetime_patch_sha256'], hashlib.sha256((self.root/key).read_bytes()).hexdigest())
        self.assertEqual(receipt['source_sha256'][key], receipt['h3_lifetime_patch_sha256'])
        for name in TRANSPORT_LIFETIME_INPUTS:
            key = 'third_party/xray-native-dns/' + name
            self.assertEqual(receipt['source_sha256'][key], hashlib.sha256((self.root/key).read_bytes()).hexdigest())

    def test_h3_patch_mutation_refuses_both_ordinary_and_routing_receipts(self):
        patch = self.root/'third_party/xray-native-dns/h3_lifetime_patch.py'
        for routing in (False, True):
            with self.subTest(routing=routing):
                patch.write_text('shared classic fixture')
                result = self.run_builder(routing=routing, MUTATE_INPUT=str(patch))
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(list(self.output.glob('*-preview-*.json')))

    def test_h3_patch_symlink_refused_before_mock_compile(self):
        patch = self.root/'third_party/xray-native-dns/h3_lifetime_patch.py'
        patch.unlink(); patch.symlink_to(self.mobile/'mobile.go')
        for routing in (False, True):
            with self.subTest(routing=routing):
                self.assertNotEqual(self.run_builder(routing=routing).returncode, 0)
        self.assertFalse(any(c['tool']=='go' and c['args'][0]=='build' for c in self.recorded()))

    def test_optin_requires_explicit_target_before_go(self):
        self.environment.pop('TARGET_DIR')
        self.assertNotEqual(self.run_builder(routing=True).returncode,0)
        self.assertEqual(self.recorded(),[])

    def test_balancer_option_composes_with_either_runtime(self):
        for routing in (False, True):
            with self.subTest(routing=routing):
                result = self.run_builder(routing=routing, XRAY_BALANCER_DIAGNOSTICS='1',
                    XRAY_BUILD_ARMV7='0', XRAY_BUILD_X86='0', XRAY_BUILD_X86_64='0')
                self.assertEqual(result.returncode, 0, result.stderr)
                command = [c for c in self.recorded() if c['tool'] == 'go' and c['args'][0] == 'build'][-1]
                self.assertIn('-tags=' + (TAGS + ',' if routing else '') + BALANCER_TAGS, command['args'])
                self.assertIn('-mod=readonly', command['args'])
                self.assertEqual((Path(command['cwd'])/'balancer-applied').read_text(),
                    'routing' if routing else 'classic')
                label = 'routing' if routing else 'classic'
                receipt, = self.output.glob(label + '-preview-*.json')
                state = json.loads(receipt.read_text())
                self.assertEqual(state['balancer_diagnostics_capability_expected'], 1)
                self.assertIn('third_party/xray-balancer-diagnostics/overlay/main/native_balancer_cli.go',
                    state['source_sha256'])
                self.assertIsNotNone(state['mobile_copy_sha256'])

    def test_balancer_option_requires_explicit_target_before_go(self):
        self.environment.pop('TARGET_DIR')
        result = self.run_builder(XRAY_BALANCER_DIAGNOSTICS='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.recorded(), [])

    def assert_ordinary_output_symlink_refused(self, file_link):
        self.output.mkdir()
        abi=self.output/'x86_64'
        if file_link:
            abi.mkdir();(abi/'libxray.so').symlink_to(self.cache/'go.mod')
        else:
            abi.symlink_to(self.cache,target_is_directory=True)
        before=tree(self.cache)
        result=self.run_builder(XRAY_BUILD_ARM64='0',XRAY_BUILD_ARMV7='0',XRAY_BUILD_X86='0',XRAY_BUILD_X86_64='1')
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(any(c['tool']=='go' and c['args'][0]=='build' for c in self.recorded()))
        self.assertEqual(tree(self.cache),before)

    def test_ordinary_abi_symlink_is_refused_before_compiler(self):
        self.assert_ordinary_output_symlink_refused(False)

    def test_ordinary_output_file_symlink_is_refused_before_compiler(self):
        self.assert_ordinary_output_symlink_refused(True)

    def test_ordinary_cache_output_refused_before_directory_creation(self):
        output=self.cache/'uncreated-output'
        before=tree(self.cache)
        result=self.run_builder(TARGET_DIR=str(output))
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(output.exists())
        self.assertEqual(tree(self.cache),before)
        self.assertFalse(any(c['tool']=='go' and c['args'][0]=='build' for c in self.recorded()))

    def test_wrong_pin_or_checksum_refused_before_copy_or_build(self):
        for values in [{'PIN_VERSION':'wrong'},{'PIN_SUM':'wrong'}]:
            with self.subTest(values=values):
                result=self.run_builder(routing=True,**values)
                self.assertNotEqual(result.returncode,0)
        self.assertFalse(any(c['tool'] in ['routing','protect'] or c.get('args',[None])[0]=='build' for c in self.recorded()))

    def test_mobile_pin_mismatch_refused_before_go(self):
        (self.mobile/'go.sum').write_text('wrong\n')
        self.assertNotEqual(self.run_builder(routing=True).returncode,0)
        self.assertEqual(self.recorded(),[])

    def test_protection_composition_failure_never_edits_or_builds(self):
        self.assertNotEqual(self.run_builder(routing=True,PROTECT_FAIL='1').returncode,0)
        self.assertFalse(any(c['tool']=='go' and c['args'][0] in ['build','list'] or c['tool']=='go' and c['args'][:2]==['mod','edit'] for c in self.recorded()))

    def test_readonly_failure_is_not_tidy_or_success(self):
        self.assertNotEqual(self.run_builder(routing=True,GRAPH_FAIL='1').returncode,0)
        self.assertFalse(any(c['tool']=='go' and (c['args'][0]=='build' or c['args'][:2]==['mod','tidy']) for c in self.recorded()))
        self.assertFalse(list(self.output.glob('routing-preview-*.json')))

    def test_failed_mobile_graph_surfaces_bounded_stderr_and_original_status(self):
        for message, absent in [('fixture-nativecli-graph-primary-error', ''),
                                ('private-prefix-not-replayed-' + 'x' * 20000 + '\nfixture-nativecli-graph-tail',
                                 'private-prefix-not-replayed-')]:
            with self.subTest(large=bool(absent)):
                result = self.run_builder(routing=True, GRAPH_FAIL_STAGE='mobile', GRAPH_EXIT='7', GRAPH_STDERR=message)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('ROUTING_GRAPH_FAILURE stage=mobile exit=7', result.stderr)
                self.assertIn(message.splitlines()[-1], result.stderr)
                if absent:
                    self.assertNotIn(absent, result.stderr)
                    self.assertIn('tail_bytes=8192', result.stderr)
                self.assertIn('CalledProcessError', result.stderr)
                self.assertFalse(any(c['tool']=='go' and (c['args'][0]=='build' or c['args'][:2]==['mod','tidy']) for c in self.recorded()))
                self.assertFalse(list(self.output.glob('routing-preview-*.json')))

    def test_wrong_selected_module_copy_refused_before_build(self):
        self.assertNotEqual(self.run_builder(routing=True,WRONG_SELECTION='1').returncode,0)
        self.assertFalse(any(c['tool']=='go' and c['args'][0]=='build' for c in self.recorded()))

    def test_source_and_cache_mutations_never_publish_receipt(self):
        for target in [self.mobile/'mobile.go',self.cache/'go.mod',self.mobile/'new-source.go']:
            with self.subTest(target=target):
                self.assertNotEqual(self.run_builder(routing=True,MUTATE_INPUT=str(target)).returncode,0)
                self.assertFalse(list(self.output.glob('routing-preview-*.json')))

    def test_copy_mutation_and_empty_abi_selection_never_publish_receipt(self):
        self.assertNotEqual(self.run_builder(routing=True,MUTATE_COPY='1').returncode,0)
        self.assertFalse(list(self.output.glob('routing-preview-*.json')))
        self.calls.unlink()
        self.assertNotEqual(self.run_builder(routing=True,XRAY_BUILD_ARM64='0',XRAY_BUILD_ARMV7='0',
                                             XRAY_BUILD_X86='0',XRAY_BUILD_X86_64='0').returncode,0)
        self.assertFalse(any(c['tool']=='go' and c['args'][0]=='build' for c in self.recorded()))
        self.assertFalse(list(self.output.glob('routing-preview-*.json')))

    def test_single_abi_preserves_unknown_receipt(self):
        self.output.mkdir();prior=self.output/'routing-preview-keep.json';prior.write_text('unrelated receipt')
        result=self.run_builder(routing=True,XRAY_BUILD_ARM64='0',XRAY_BUILD_ARMV7='0',XRAY_BUILD_X86='0')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(prior.read_text(),'unrelated receipt')
        receipt=json.loads(next(p for p in self.output.glob('routing-preview-*.json') if p!=prior).read_text())
        self.assertEqual(receipt['selected_abis'],['x86_64'])
        self.assertEqual(list(receipt['artifacts_sha256']),['x86_64/libxray.so'])

    def test_optin_refuses_output_in_cache_or_source_before_writes(self):
        protected = [self.cache.parent, self.mobile, self.root/'third_party/xray-vpn-routing',
                     self.script.parent/'xray-protect']
        for directory in protected:
            with self.subTest(directory=directory):
                target = directory/'new-preview-output'
                before = tree(directory)
                result = self.run_builder(routing=True, TARGET_DIR=str(target))
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(target.exists())
                self.assertEqual(tree(directory), before)
        self.assertFalse(any(c['tool'] in ['routing', 'protect'] or
                             c['tool']=='go' and c['args'][0]=='build'
                             for c in self.recorded()))

    def test_optin_resolves_output_symlink_before_cache_guard(self):
        target = self.root/'cache-alias'
        target.symlink_to(self.cache.parent, target_is_directory=True)
        before = tree(self.cache.parent)
        result = self.run_builder(routing=True, TARGET_DIR=str(target/'new-preview-output'))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((target/'new-preview-output').exists())
        self.assertEqual(tree(self.cache.parent), before)
        self.assertFalse(any(c['tool']=='go' and c['args'][0]=='build' for c in self.recorded()))

    def test_optin_allows_explicit_official_output_directory(self):
        target = self.root/'android_runtime/xray_android/src/main/jniLibs'
        result = self.run_builder(routing=True, TARGET_DIR=str(target), XRAY_BUILD_ARM64='0',
                                  XRAY_BUILD_ARMV7='0', XRAY_BUILD_X86='0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((target/'x86_64/libxray.so').is_file())
        self.assertEqual(len(list(target.glob('routing-preview-*.json'))), 1)

    def test_optin_refuses_selected_abi_or_binary_symlink_before_writes(self):
        self.output.mkdir()
        abi = self.output/'x86_64'
        for link_kind in ['directory', 'binary']:
            with self.subTest(link_kind=link_kind):
                if link_kind == 'directory':
                    abi.symlink_to(self.cache, target_is_directory=True)
                else:
                    abi.mkdir()
                    (abi/'libxray.so').symlink_to(self.mobile/'mobile.go')
                try:
                    before_cache, before_mobile = tree(self.cache), tree(self.mobile)
                    self.calls.unlink(missing_ok=True)
                    result = self.run_builder(routing=True, XRAY_BUILD_ARM64='0',
                                              XRAY_BUILD_ARMV7='0', XRAY_BUILD_X86='0')
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(tree(self.cache), before_cache)
                    self.assertEqual(tree(self.mobile), before_mobile)
                    self.assertFalse(any(c['tool']=='go' and c['args'][0]=='build'
                                         for c in self.recorded()))
                finally:
                    if link_kind == 'directory':
                        abi.unlink()
                    else:
                        (abi/'libxray.so').unlink()
                        abi.rmdir()


if __name__ == '__main__':
    unittest.main()
