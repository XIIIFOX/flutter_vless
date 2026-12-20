# Xray Android Runtime

This library packages the native runtime used by `flutter_vless_android`.
Native libraries and geodata live here rather than in the Dart wrapper:

```text
android_runtime/xray_android/src/main/jniLibs/
android_runtime/xray_android/src/main/assets/
```

Maven coordinates:

```text
dev.tfox.fluttervless:xray-android:26.11.9-protect3
```

The plugin resolves this version from a [fixed Maven repository](https://raw.githubusercontent.com/XIIIFOX/flutter_vless/f5c5004a7f947434e377aa93d79ad2874ede03c2/dev/tfox/fluttervless/xray-android/26.11.9-protect3/xray-android-26.11.9-protect3.pom).
The signed bundle passed validation. Central blocked publication because
of the monthly release size limit. The snapshot contains all 40 files from
the same signed bundle, including the detached signatures and checksums.

The AAR includes `libxray.so` and `libtun2socks.so` for `armeabi-v7a`, `arm64-v8a`,
`x86` and `x86_64`, plus full `geoip.dat` and `geosite.dat`. Native libraries
retain 16 KiB page alignment. The runtime requires the matching Android socket
broker; see [Android integration](../../packages/flutter_vless_android/android/XRAY_SETUP.md).

For build provenance, checksums and the full publication procedure, use the
[Android Maven release guide](../../doc/release/android-runtime-maven-central.md).

The manual **Publish Android Runtime AAR** workflow rebuilds all four
native-routing-capable Core ABIs with Go 1.27.3, retains the selected tun2socks workers and geodata,
verifies the AAR and source inputs, signs an isolated Maven repository and uploads
that exact bundle. Local fixture packaging does not rebuild the native Core.

The publisher requires a verified `dev.tfox` namespace and these GitHub Secrets
in the `maven-central` environment:

```text
MAVEN_CENTRAL_USERNAME
MAVEN_CENTRAL_PASSWORD
SIGNING_IN_MEMORY_KEY
SIGNING_IN_MEMORY_KEY_PASSWORD
```

Use a Central Portal token for the username/password pair and an ASCII-armored
private key block for in-memory signing. The Maven `groupId` is
`dev.tfox.fluttervless`.

The upload ZIP contains only version files below
`dev/tfox/fluttervless/xray-android/<version>/`: POM, AAR, sources/javadoc JARs,
signatures and checksums. Exclude `maven-metadata.xml*` and Gradle `.module*`
files. Published coordinates are immutable.

When updating Core, review the pinned source and overlays, verify all ABIs and
signatures, then publish the already verified payload. Compare public Maven and
GitHub bytes before changing consumer defaults and checksums. The workflow waits
for its existing Central deployment instead of uploading another bundle after a
status error. Native runtime and Dart package versions remain independent.


## Android TCP worker for 26.11.9-protect3

The release producer keeps the routing-enabled Core and listener fixes from
protect2 and changes the four pinned tun2socks binaries. The ordinary worker
accepts a new eligible SYN for a closed tuple while keeping the gVisor replay,
timestamp and admission checks. The [source transformation](../../third_party/tun2socks-native/android/forwarder.py)
applies to a pinned copy of gVisor. Its regression exercises the upstream and
patched paths, including duplicate SYNs.

From the repository root with Go 1.26.3 for tun2socks and NDK 28.2.13676358:

```sh
bash packages/flutter_vless_android/android/build_tun2socks.sh --check
python3 tool/verify_android_runtime_inputs.py
python3 tool/fixtures/tcp_tuple_reuse/run.py --cache "$PWD/build/tuple-modules" --fetch --race --android-delay
```

The cache directory for `--fetch` must be new. Omit `--fetch` to reuse it
offline. The publisher builds Xray separately with its own Go 1.27.3 toolchain.
Both packager and publisher check the staged AAR contents. Android consumers
must create the private worker config with mode 0600 before writing SOCKS
credentials. Update the plugin, whitelist and public artifact digests together
only after the selected public Maven repository serves the signed release.
