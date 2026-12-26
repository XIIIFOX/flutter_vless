package com.github.tfox.flutter_vless.xray.core

import com.github.tfox.flutter_vless.xray.dto.XrayConfig
import com.google.gson.JsonParser
import java.io.File
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class XrayCoreManagerTest {
    @Test fun sharedDnsDataMapsSurviveActualPreparationAndRuntimeNormalization() {
        val cases = JSONArray(requireNotNull(javaClass.getResource("/dns-data-maps.json")).readText())
        assertEquals(5, cases.length())
        fun field(value: JSONObject, name: String) = value.keys().asSequence().single {
            it.replace('ſ', 's').replace('K', 'k').lowercase(java.util.Locale.ROOT) == name
        }
        for (index in 0 until cases.length()) {
            val item = cases.getJSONObject(index); val label = item.getString("name")
            val source = item.getJSONObject("config"); val before = source.toString()
            val dns = source.getJSONObject(field(source, "dns"))
            val prepared = AndroidTunnelDnsPolicy.prepare(before, environment = { error("Unexpected DNS environment lookup") }) {
                error("Caller DNS data must not bootstrap an endpoint")
            }
            val copied = JSONObject(prepared.configJson)
            assertEquals(label, dns.toString(), copied.getJSONObject(field(copied, "dns")).toString())
            assertTrue(prepared.bootstrapHostnames.isEmpty()); assertTrue(prepared.bootstrapAddresses.isEmpty())
            val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = prepared.configJson)
            val runtime = XrayCoreManager.buildRuntimeConfigJson(profile, File("."), credentials, prepared,
                tcpAvailable = { true })
            val actualDns = runtime.getJSONObject("dns")
            val hosts = actualDns.getJSONObject(field(actualDns, "hosts"))
            assertTrue("$label lost the allowInsecure hostname", hosts.has("allowInsecure"))
            assertEquals("$label changed a domain alias", "MiXeD.Target.Invalid", hosts.getString("network"))
            assertTrue("$label renamed a hostname", hosts.has("xHTTPSettings"))
            assertTrue("$label renamed a hostname", hosts.has("httpUpgradeSettings"))
            assertTrue("$label renamed a hostname", hosts.has("splitHTTPSettings"))
            assertEquals("$label changed caller DNS", dns.toString(), actualDns.toString())
            assertEquals(label, before, source.toString())
            assertEquals(label, prepared.configJson, profile.V2RAY_FULL_JSON_CONFIG)
        }
    }

    @Test fun unknownDnsFieldsRemainDataWhileRealStreamAndTlsNormalizationStillApplies() {
        val source = JSONObject("""{
          "dns":{"hosts":{"control.invalid":"192.0.2.8"},"servers":["tcp://192.0.2.53:53"],
            "unknown":{"allowInsecure":false,"network":"XHTTP"}},
          "outbounds":[{"protocol":"http","settings":{"address":"192.0.2.7","port":443},
            "streamSettings":{"network":"TCP","security":"tls","tlsSettings":{"allowInsecure":false,"serverName":"control.invalid"}}}],
          "extension":{"dns":{"hosts":{"allowInsecure":"192.0.2.8","network":"MiXeD","xHTTPSettings":"opaque"}}}
        }""")
        val before = source.toString(); val prepared = AndroidTunnelDnsPolicy.prepare(before)
        val runtime = XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = prepared.configJson),
            File("."), credentials, prepared, tcpAvailable = { true })
        val stream = runtime.getJSONArray("outbounds").getJSONObject(0).getJSONObject("streamSettings")
        assertEquals("tcp", stream.getString("network"))
        assertFalse(stream.getJSONObject("tlsSettings").has("allowInsecure"))
        assertEquals("control.invalid", stream.getJSONObject("tlsSettings").getString("serverName"))
        val dnsUnknown = runtime.getJSONObject("dns").getJSONObject("unknown")
        assertEquals(source.getJSONObject("dns").getJSONObject("unknown").toString(), dnsUnknown.toString())
        val lookalike = runtime.getJSONObject("extension").getJSONObject("dns").getJSONObject("hosts")
        assertEquals(source.getJSONObject("extension").getJSONObject("dns").getJSONObject("hosts").toString(), lookalike.toString())
        assertEquals(before, source.toString())
        for (alias in listOf("DNS", "DNſ")) {
            val ambiguous = JSONObject().put("dns", JSONObject()).put(alias, JSONObject())
                .put("outbounds", JSONArray().put(JSONObject().put("protocol", "freedom")))
            org.junit.Assert.assertThrows(IllegalArgumentException::class.java) {
                XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = ambiguous.toString()),
                    File("."), credentials, tcpAvailable = { true })
            }
        }
    }

    @Test fun sharedFakeDnsProfilesPreserveCallerInputsAndEnableOnlyPrivateRestoration() {
        val cases = JSONArray(requireNotNull(javaClass.getResource("/fakedns.json")).readText())
        assertEquals(5, cases.length())
        for (index in 0 until cases.length()) {
            val item = cases.getJSONObject(index); val label = item.getString("name")
            val input = item.getJSONObject("config"); val before = input.toString()
            val prepared = AndroidTunnelDnsPolicy.prepare(before) { error("FakeDNS must not bootstrap endpoints") }
            val copied = JSONObject(prepared.configJson)
            assertEquals(label, input.getJSONObject("dns").toString(), copied.getJSONObject("dns").toString())
            assertEquals(label, input.getJSONArray("inbounds").toString(), copied.getJSONArray("inbounds").toString())
            val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = prepared.configJson)
            val runtime = XrayCoreManager.buildRuntimeConfigJson(profile, File("."), credentials, prepared)
            val originalInputs = input.getJSONArray("inbounds")
            for (i in 0 until originalInputs.length())
                assertEquals(label, originalInputs.getJSONObject(i).toString(), runtime.getJSONArray("inbounds").getJSONObject(i).toString())
            val privateInput = runtime.getJSONArray("inbounds").getJSONObject(originalInputs.length())
            assertEquals(label, prepared.managedInboundTag, privateInput.getString("tag"))
            val sniffing = privateInput.getJSONObject("sniffing")
            assertTrue(label, sniffing.getBoolean("routeOnly"))
            assertTrue(label, (0 until sniffing.getJSONArray("destOverride").length()).any {
                sniffing.getJSONArray("destOverride").getString(it) == "fakedns"
            })
            assertEquals(label, before, input.toString())
            assertEquals(label, prepared.configJson, profile.V2RAY_FULL_JSON_CONFIG)
            for (key in input.keys().asSequence().filter { it.replace('ſ', 's').lowercase() == "fakedns" })
                assertEquals(label, input.get(key).toString(), runtime.get(key).toString())
        }
    }

    @Test fun inactiveFakeDnsAndDiscardedProxyDnsDoNotChangePrivateOrImportedSniffing() {
        for (engine in listOf<Any?>(null, JSONObject.NULL)) {
            val source = JSONObject("""{"inbounds":[],"outbounds":[{"tag":"proxy","protocol":"http","settings":{"address":"192.0.2.17","port":443}}],"dns":{"servers":["localhost"]}}""")
            if (engine != null) source.put("fakeDns", engine)
            val prepared = AndroidTunnelDnsPolicy.prepare(source.toString())
            val runtime = XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = prepared.configJson), File("."), credentials, prepared)
            assertEquals("[\"http\",\"tls\",\"quic\"]", runtime.getJSONArray("inbounds").getJSONObject(0)
                .getJSONObject("sniffing").getJSONArray("destOverride").toString())
        }
        val source = """{"inbounds":[],"outbounds":[{"tag":"proxy","protocol":"http","settings":{"address":"192.0.2.17","port":443}}],"dns":{"servers":["fakedns"]}}"""
        val prepared = AndroidTunnelDnsPolicy.prepare(source, "proxy")
        val runtime = XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = prepared.configJson,
            ANDROID_DNS_POLICY = "proxy"), File("."), credentials, prepared)
        assertEquals("[\"http\",\"tls\",\"quic\"]", runtime.getJSONArray("inbounds").getJSONObject(0)
            .getJSONObject("sniffing").getJSONArray("destOverride").toString())
    }

    @Test fun availabilityChecksSkipCallerRangesApiAndMetricsWithoutChangingTheirSource() {
        val source = JSONObject("""{"inbounds":[{"tag":"caller","listen":"127.0.0.1","port":"10807-10808","protocol":"dokodemo-door","settings":{"address":"127.0.0.1"}}],"api":{"tag":"caller-api","listen":"127.0.0.1:10809","services":["StatsService"]},"metrics":{"tag":"caller-metrics","listen":"127.0.0.1:+10810"},"outbounds":[{"protocol":"freedom"}]}""")
        val before = source.toString(); val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = before)
        val checked = mutableListOf<Int>()
        val output = XrayCoreManager.buildRuntimeConfigJson(profile, File("."), credentials,
            tcpAvailable = { checked.add(it); it != 10811 })
        assertEquals(listOf(10811,10812),checked)
        assertEquals(10812,profile.LOCAL_SOCKS5_PORT);assertEquals(0,profile.LOCAL_API_PORT)
        assertEquals(source.getJSONObject("api").toString(),output.getJSONObject("api").toString())
        assertEquals(source.getJSONObject("metrics").toString(),output.getJSONObject("metrics").toString())
        assertEquals(source.getJSONArray("inbounds").getJSONObject(0).toString(),output.getJSONArray("inbounds").getJSONObject(0).toString())
        assertEquals(before,source.toString());assertEquals(before,profile.V2RAY_FULL_JSON_CONFIG)
    }

    @Test fun availabilityChecksWrapAndKeepGeneratedSocksOutOfThePrivateApiCandidates() {
        val raw = """{"inbounds":[{"port":1024,"protocol":"dokodemo-door","settings":{"address":"127.0.0.1"}}],"outbounds":[{"protocol":"freedom"}]}"""
        val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = raw, LOCAL_SOCKS5_PORT = 65535, LOCAL_API_PORT = 65535)
        val checked = mutableListOf<Int>()
        val output = XrayCoreManager.buildRuntimeConfigJson(profile, File("."), credentials,
            tcpAvailable = { checked.add(it); it == 1025 || it == 1027 })
        assertEquals(listOf(65535,1025,65535,1026,1027),checked)
        assertEquals(1025,profile.LOCAL_SOCKS5_PORT);assertEquals(1027,profile.LOCAL_API_PORT)
        val ports=(0 until output.getJSONArray("inbounds").length()).map { output.getJSONArray("inbounds").getJSONObject(it).getInt("port") }
        assertEquals(listOf(1024,1025,1027),ports);assertEquals(raw,profile.V2RAY_FULL_JSON_CONFIG)
    }

    @Test fun availabilityChecksAreBoundedPerListenerWhileTheDefaultBuilderNeverTouchesTheKernel() {
        val source = """{"inbounds":[{"port":"10807-10810","protocol":"dokodemo-door","settings":{"address":"127.0.0.1"}}],"metrics":{"listen":"127.0.0.1:10811"},"outbounds":[{"protocol":"freedom"}]}"""
        val checked = mutableListOf<Int>()
        org.junit.Assert.assertThrows(IllegalStateException::class.java) {
            XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = source), File("."), credentials,
                tcpAvailable = { checked.add(it); false })
        }
        assertEquals((10812 until 10844).toList(),checked)
        val apiChecks = mutableListOf<Int>()
        org.junit.Assert.assertThrows(IllegalStateException::class.java) {
            XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = """{"outbounds":[{"protocol":"freedom"}]}"""), File("."), credentials,
                tcpAvailable = { apiChecks.add(it); it == 10807 })
        }
        assertEquals(listOf(10807)+(10809 until 10841).toList(),apiChecks)
        org.mockito.Mockito.mockConstruction(java.net.ServerSocket::class.java).use { sockets ->
            val profile=XrayConfig(V2RAY_FULL_JSON_CONFIG = source)
            XrayCoreManager.buildRuntimeConfigJson(profile,File("."),credentials)
            assertEquals(10812,profile.LOCAL_SOCKS5_PORT);assertTrue(sockets.constructed().isEmpty())
        }
    }

    @Test fun sharedLocalhostServerTagStatesKeepCallerDnsAndOutboundsWithoutBootstrap() {
        val cases = JSONArray(requireNotNull(javaClass.getResource("/dns-default-tags.json")).readText())
        assertEquals(3, cases.length())
        for (index in 0 until cases.length()) {
            val item = cases.getJSONObject(index); val label = item.getString("name")
            val source = item.getJSONObject("config"); val before = source.toString()
            val prepared = AndroidTunnelDnsPolicy.prepare(before, "config") {
                error("$label must not invoke a preparer bootstrap resolver")
            }
            assertTrue(prepared.bootstrapHostnames.isEmpty()); assertTrue(prepared.bootstrapAddresses.isEmpty())
            val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = prepared.configJson)
            val runtime = XrayCoreManager.buildRuntimeConfigJson(profile, File("build/test-files/default-dns-tags"), credentials, prepared)
            for (output in listOf(JSONObject(prepared.configJson), runtime)) {
                assertEquals("$label/caller DNS changed", source.getJSONObject("dns").toString(), output.getJSONObject("dns").toString())
                val originalServer = source.getJSONObject("dns").getJSONArray("servers").getJSONObject(0)
                val actualServer = output.getJSONObject("dns").getJSONArray("servers").getJSONObject(0)
                assertEquals("$label/tag presence changed", originalServer.has("tag"), actualServer.has("tag"))
                if (originalServer.has("tag")) assertEquals(label, originalServer.get("tag"), actualServer.get("tag"))
                val original = source.getJSONArray("outbounds"); val actual = output.getJSONArray("outbounds")
                assertEquals(label, original.length() + 1, actual.length())
                for (outbound in 0 until original.length())
                    assertEquals("$label/caller outbound changed", original.get(outbound).toString(), actual.get(outbound).toString())
            }
            assertEquals(label, before, source.toString())
        }
    }

    @Test fun callerApiAndWholeStatisticsPolicyRemainUnchangedWithoutPrivateApi() {
        for (api in listOf<Any>(JSONObject.NULL, JSONObject("""{"tag":"caller-api","listen":"127.0.0.1:10807","services":["HandlerService","RoutingService","StatsService"],"unknown":{"network":"UNCHANGED","allowInsecure":true}}"""))) {
            for (policy in listOf<Any>(JSONObject.NULL, JSONObject("""{"system":{"statsOutboundUplink":false,"statsOutboundDownlink":false},"levels":{"8":{"bufferSize":3}},"unknown":{"allowInsecure":true}}"""))) {
                val source = JSONObject().put("API", api).put("StAtS", JSONObject.NULL).put("PoLiCy", policy)
                    .put("inbounds", JSONArray().put(JSONObject("""{"protocol":"http","port":18080,"tag":"caller-input"}""")))
                    .put("outbounds", JSONArray().put(JSONObject("""{"protocol":"freedom","tag":"direct"}""")))
                    .put("routing", JSONObject("""{"domainStrategy":"AsIs","rules":[{"inboundTag":["caller-input"],"outboundTag":"direct"}]}"""))
                val original = source.toString()
                val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = original)
                val output = XrayCoreManager.buildRuntimeConfigJson(profile, File("build/test-files/caller-api"), credentials)
                assertEquals(api.toString(), output.get("api").toString())
                assertTrue(output.isNull("stats"))
                assertEquals(policy.toString(), output.get("policy").toString())
                assertEquals(source.getJSONObject("routing").toString(), output.getJSONObject("routing").toString())
                assertEquals(2, output.getJSONArray("inbounds").length())
                assertEquals(0, profile.LOCAL_API_PORT)
                assertEquals(original, source.toString())
            }
        }
    }

    @Test fun ownedApiAddsOnlyWhollyAbsentStatisticsRootsAndRejectsAmbiguousAliases() {
        for (policy in listOf<Any>(JSONObject.NULL, JSONObject("""{"system":{"statsOutboundUplink":false},"levels":{"8":{"handshake":2}}}"""))) {
            val source = JSONObject().put("\u017ftat\u017f", JSONObject.NULL).put("POLICY", policy)
                .put("outbounds", JSONArray().put(JSONObject().put("protocol", "freedom")))
            val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = source.toString(), LOCAL_API_PORT = 0)
            val output = XrayCoreManager.buildRuntimeConfigJson(profile, File("build/test-files/owned-api"), credentials)
            assertTrue(output.isNull("stats"))
            assertEquals(policy.toString(), output.get("policy").toString())
            assertEquals("StatsService", output.getJSONObject("api").getJSONArray("services").getString(0))
            assertTrue(profile.LOCAL_API_PORT in 1..65535)
        }
        for (port in listOf(-1, 65536)) {
            try {
                XrayCoreManager.buildRuntimeConfigJson(XrayConfig(LOCAL_API_PORT = port,
                    V2RAY_FULL_JSON_CONFIG = """{"outbounds":[{"protocol":"freedom"}]}"""), File("build/test-files/invalid-private-api"), credentials)
                org.junit.Assert.fail("Only the explicit no-owned-API sentinel may use the default preference")
            } catch (_: IllegalArgumentException) { }
        }
        for (fields in listOf("\"api\":null,\"API\":{}", "\"stats\":{},\"\u017ftats\":null", "\"policy\":{},\"PoLiCy\":null")) {
            try {
                XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = """{$fields,"outbounds":[{"protocol":"freedom"}]}"""), File("build/test-files/duplicate-roots"), credentials)
                org.junit.Assert.fail("Ambiguous caller roots must be rejected")
            } catch (_: IllegalArgumentException) { }
        }
    }

    @Test fun callerApiDisablesStatisticsPollingWithoutAFallbackPort() {
        assertEquals(null, XrayCoreManager.statsQueryPort(null))
        for (port in listOf(0, -1, 65536))
            assertEquals(null, XrayCoreManager.statsQueryPort(XrayConfig(LOCAL_API_PORT = port)))
        assertEquals(18081, XrayCoreManager.statsQueryPort(XrayConfig(LOCAL_API_PORT = 18081)))
        val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = """{"api":null,"outbounds":[{"protocol":"freedom"}]}""")
        val output = XrayCoreManager.buildRuntimeConfigJson(profile, File("build/test-files/no-caller-poll"), credentials)
        assertEquals(null, XrayCoreManager.statsQueryPort(profile))
        assertFalse(output.has("routing"))
        assertEquals(1, output.getJSONArray("inbounds").length())
        assertTrue(output.has("stats"))
        assertTrue(output.getJSONObject("policy").getJSONObject("system").getBoolean("statsOutboundUplink"))
    }

    @Test fun sharedFullConfigCorpusPreservesCallerApiStatsPolicyAndPrivateAdapter() {
        val cases = JSONArray(requireNotNull(javaClass.getResource("/full-config.json")).readText())
        assertEquals(6, cases.length())
        for (index in 0 until cases.length()) {
            val item = cases.getJSONObject(index); val label = item.getString("name")
            val source = item.getJSONObject("config"); val before = source.toString()
            val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = before)
            val output = XrayCoreManager.buildRuntimeConfigJson(profile, File("build/test-files/shared-full-config"), credentials)
            assertEquals("$label/caller outbound order, protocol or tag changed", source.getJSONArray("outbounds").toString(),
                output.getJSONArray("outbounds").toString())
            fun field(key: String) = key.replace('\u017f', 's').replace('\u212a', 'k').lowercase(java.util.Locale.ROOT)
            for (key in source.keys()) if (field(key) in setOf("api", "stats", "policy")) {
                val expected = if (label == "private_api_retains_caller_stats_policy" && field(key) == "policy")
                    JSONObject(source.getJSONObject(key).toString()).put("system", JSONObject()
                        .put("statsInboundUplink", true).put("statsInboundDownlink", true))
                else source.get(key)
                assertEquals("$label/$key", expected.toString(), output.get(field(key)).toString())
            }
            val callerApi = source.keys().asSequence().any { field(it) == "api" }
            assertEquals(label, if (callerApi) 1 else 2, output.getJSONArray("inbounds").length())
            if (callerApi) {
                assertEquals(label, 0, profile.LOCAL_API_PORT)
                assertFalse(label, output.has("routing"))
            } else {
                assertTrue(label, profile.LOCAL_API_PORT > 0)
                assertEquals(label, "StatsService", output.getJSONObject("api").getJSONArray("services").getString(0))
            }
            if (label == "untagged_direct_null_preserves_default_and_caller_dns") {
                val prepared = AndroidTunnelDnsPolicy.prepare(before, "config") {
                    error("Caller-root DNS must not bootstrap a direct-only endpoint")
                }
                val dnsOutput = JSONObject(prepared.configJson)
                val expected = source.getJSONArray("outbounds"); val actual = dnsOutput.getJSONArray("outbounds")
                assertEquals(expected.length() + 1, actual.length())
                for (outbound in 0 until expected.length())
                    assertEquals("$label/DNS preparation changed caller outbound order", expected.get(outbound).toString(),
                        actual.get(outbound).toString())
                assertTrue(actual.getJSONObject(0).has("tag")); assertTrue(actual.getJSONObject(0).isNull("tag"))
                assertEquals("freedom", actual.getJSONObject(0).getString("protocol"))
                assertEquals(source.getJSONObject("dns").toString(), dnsOutput.getJSONObject("dns").toString())
                assertTrue(prepared.bootstrapHostnames.isEmpty()); assertTrue(prepared.bootstrapAddresses.isEmpty())
            }
            if (label == "full_prefixed_hosts_bootstrap_named_doh") {
                val prepared = AndroidTunnelDnsPolicy.prepare(before, "config") {
                    error("Caller named DoH hosts must not invoke the preparer resolver")
                }
                val dnsOutput = JSONObject(prepared.configJson)
                val actualDns = dnsOutput.getJSONObject("dns")
                assertEquals(source.getJSONObject("dns").toString(), actualDns.toString())
                assertEquals("192.0.2.53", actualDns.getJSONObject("hosts").getString("full:resolver.invalid"))
                assertFalse(actualDns.getJSONObject("hosts").has("resolver.invalid"))
                assertEquals("UseIP", actualDns.getString("queryStrategy"))
                val server = actualDns.getJSONArray("servers").getJSONObject(0)
                assertEquals("https://resolver.invalid/dns-query", server.getString("address"))
                assertEquals("caller-doh", server.getString("tag"))
                val expected = source.getJSONArray("outbounds"); val actual = dnsOutput.getJSONArray("outbounds")
                assertEquals(expected.length() + 1, actual.length())
                for (outbound in 0 until expected.length())
                    assertEquals("$label/DNS preparation changed caller outbounds", expected.get(outbound).toString(),
                        actual.get(outbound).toString())
                assertTrue(prepared.bootstrapHostnames.isEmpty()); assertTrue(prepared.bootstrapAddresses.isEmpty())
            }
            assertEquals(label, before, source.toString())
        }
    }

    @Test fun callerRootDnsRelayBindsOnlyTheNativePreparedPrivateAdapter() {
        val source = """{
          "dns":{"hosts":{"caller.test":"192.0.2.8"},"servers":["localhost"],"tag":"caller-dns","queryStrategy":"UseIPv4"},
          "inbounds":[{"tag":"flutter-vless-tun","protocol":"socks","listen":"127.0.0.1","port":10808,
            "settings":{"auth":"noauth","udp":true}}],
          "outbounds":[{"tag":"direct","protocol":"freedom"}],
          "routing":{"rules":[{"inboundTag":["caller-dns"],"outboundTag":"direct"}]}
        }"""
        val prepared = AndroidTunnelDnsPolicy.prepare(source)
        val profile = XrayConfig(V2RAY_FULL_JSON_CONFIG = prepared.configJson, LOCAL_SOCKS5_PORT = 10808)
        val output = XrayCoreManager.buildRuntimeConfigJson(profile, File("build/test-files/root-dns"), credentials, prepared)
        assertEquals(JSONObject(source).getJSONObject("dns").toString(), output.getJSONObject("dns").toString())
        val inbounds = output.getJSONArray("inbounds")
        assertEquals("flutter-vless-tun", inbounds.getJSONObject(0).getString("tag"))
        val adapter = (0 until inbounds.length()).map { inbounds.getJSONObject(it) }
            .single { it.optInt("port") == profile.LOCAL_SOCKS5_PORT }
        assertEquals(prepared.managedInboundTag, adapter.getString("tag"))
        assertFalse(adapter.getString("tag") == "flutter-vless-tun")
        val rules = output.getJSONObject("routing").getJSONArray("rules")
        val bridge = (0 until rules.length()).map { rules.getJSONObject(it) }
            .single { it.optJSONArray("ip")?.optString(0) == AndroidTunnelDnsPolicy.VIRTUAL_SERVER + "/32" }
        assertEquals(adapter.getString("tag"), bridge.getJSONArray("inboundTag").getString(0))
        val wrongSource = profile.copy(V2RAY_FULL_JSON_CONFIG = source)
        try {
            XrayCoreManager.buildRuntimeConfigJson(wrongSource, File("build/test-files/root-dns"), credentials, prepared)
            org.junit.Assert.fail("Prepared DNS identity must be bound to its exact document")
        } catch (_: IllegalArgumentException) { }
    }

    @Test fun fakeDnsVpnGuardDoesNotRestrictProxyOnlyOrStandaloneDelay() {
        val source = """{"fakeDns":{},"dns":{"servers":["fakedns"]},"inbounds":[],"outbounds":[{"protocol":"freedom"}]}"""
        XrayCoreManager.validateConfiguration(XrayConfig(V2RAY_FULL_JSON_CONFIG = source, PROXY_ONLY = true))
        val measured = XrayCoreManager.buildDelayConfigJson(source, 20000, File("build/test-files/fakedns-delay"), credentials).first
        assertTrue(measured.has("fakeDns"))
        assertEquals("fakedns", measured.getJSONObject("dns").getJSONArray("servers").getString(0))
    }

    @Test fun unixPortListDoesNotConsumeTcpPortsOrReceivePrivateAuthentication() {
        val input = JSONObject("""{"protocol":"socks","listen":"/tmp/flutter-vless-port-corpus.sock","port":"0-65535","settings":{"auth":"password","accounts":[{"user":"caller","pass":"caller-password"}]}}""")
        val profile = JSONObject().put("inbounds", JSONArray().put(input)).put("outbounds", JSONArray().put(JSONObject().put("protocol", "freedom")))
        val config = XrayConfig(LOCAL_SOCKS5_PORT = 10807, V2RAY_FULL_JSON_CONFIG = profile.toString())
        val output = XrayCoreManager.buildRuntimeConfigJson(config, File("build/test-files/ports"), credentials)
        assertEquals(10807, config.LOCAL_SOCKS5_PORT)
        assertEquals(input.toString(), output.getJSONArray("inbounds").getJSONObject(0).toString())
    }

    @Test
    fun protectedVpnRejectsUncontrolledIcmpSocketsButKeepsNormalTransports() {
        XrayCoreManager.requireProtectedSocketSupport(JSONObject("""{"streamSettings":{"network":"tcp"}}"""))
        for (address in listOf("quic+local://dns.example", "QUIC+LOCAL://dns.example")) {
            try {
                XrayCoreManager.requireProtectedSocketSupport(JSONObject().put("DNS", JSONObject().put("Servers", JSONArray().put(address))))
                org.junit.Assert.fail("Uncontrolled QUIC DNS sockets must be rejected")
            } catch (_: IllegalArgumentException) { }
        }
        for (key in listOf("type", "Type")) {
            val value = JSONObject().put("outbounds", JSONArray().put(JSONObject().put("protocol", "freedom")
                .put("streamSettings", JSONObject().put("finalmask", JSONObject().put("udp", JSONArray().put(
                    JSONObject().put(key, "XICMP").put("settings", JSONObject().put("ips", JSONArray().put("192.0.2.9")))))))))
            try {
                XrayCoreManager.requireProtectedSocketSupport(value)
                org.junit.Assert.fail("Uncontrolled ICMP sockets must be rejected")
            } catch (_: IllegalArgumentException) { }
        }
    }
    @Test
    fun buildRuntimeConfigJson_preservesFlatVlessWithoutSynthesizingVnext() {
        val filesDir = File("build/test-files/android-normalize")
        val config = XrayConfig(
            V2RAY_FULL_JSON_CONFIG = """
                {
                  "log": {
                    "access": "/Users/dev/Desktop/access.log",
                    "error": "/Users/dev/Desktop/error.log"
                  },
                  "inbounds": [],
                  "outbounds": [
                    {
                      "tag": "proxy",
                      "protocol": "vless",
                      "settings": {
                        "address": "xhttp.example.com",
                        "port": 2043,
                        "id": "22222222-2222-4222-8222-222222222222",
                        "encryption": "$vlessEncryption",
                        "flow": "xtls-rprx-vision",
                        "level": 8,
                        "custom": {"nested": ["opaque", null, 2]}
                      },
                      "streamSettings": {
                        "network": "xhttp",
                        "security": "none"
                      }
                    }
                  ],
                  "routing": { "rules": [] }
                }
            """.trimIndent()
        )

        val output = XrayCoreManager.buildRuntimeConfigJson(config, filesDir, credentials)
        val user = output
            .getJSONArray("outbounds")
            .getJSONObject(0)
            .getJSONObject("settings")
        val source = JSONObject(config.V2RAY_FULL_JSON_CONFIG).getJSONArray("outbounds").getJSONObject(0).getJSONObject("settings")
        assertFalse(user.has("vnext"))
        assertEquals(JsonParser.parseString(source.toString()), JsonParser.parseString(user.toString()))
        val log = output.getJSONObject("log")

        assertEquals(vlessEncryption, user.getString("encryption"))
        assertEquals("xtls-rprx-vision", user.getString("flow"))
        assertEquals("none", log.getString("access"))
        assertEquals("none", log.getString("error"))
        assertTrue(output.has("api"))
        assertTrue(output.has("stats"))
        assertTrue(output.getJSONObject("policy").getJSONObject("system").getBoolean("statsOutboundDownlink"))
    }

    @Test
    fun buildRuntimeConfigJson_keepsTheOriginalLegacyVlessEndpointAndUserFields() {
        val settings = """{"vnext":[{"address":"example.invalid","port":443,
            "users":[{"id":"22222222-2222-4222-8222-222222222222","encryption":"none",
            "flow":"xtls-rprx-vision","level":0,"email":"test@example.invalid"}]}],"custom":null}"""
        val config = XrayConfig(V2RAY_FULL_JSON_CONFIG =
            """{"inbounds":[],"outbounds":[{"protocol":"vless","tag":"proxy","settings":$settings}]}""")
        val output = XrayCoreManager.buildRuntimeConfigJson(config, File("build/test-files/android-legacy"), credentials)
        val actual = output.getJSONArray("outbounds").getJSONObject(0).getJSONObject("settings")
        assertEquals(JsonParser.parseString(settings), JsonParser.parseString(actual.toString()))
    }

    @Test
    fun buildRuntimeConfigJson_injectsUniqueInboundsAndApiRouteOnPortConflicts() {
        val config = XrayConfig(
            LOCAL_SOCKS5_PORT = 10807,
            LOCAL_HTTP_PORT = 10808,
            LOCAL_API_PORT = 10809,
            V2RAY_FULL_JSON_CONFIG = """
                {
                  "inbounds": [
                    { "tag": "socks", "protocol": "dokodemo-door", "port": 10807 },
                    { "tag": "http", "protocol": "dokodemo-door", "port": 10808 },
                    { "tag": "api", "protocol": "dokodemo-door", "port": 10809 }
                  ],
                  "outbounds": [
                    {
                      "tag": "proxy",
                      "protocol": "shadowsocks",
                      "settings": {
                        "servers": [
                          {
                            "address": "ss.example.com",
                            "port": 8388,
                            "method": "2022-blake3-aes-128-gcm",
                            "password": "secret"
                          }
                        ]
                      }
                    }
                  ]
                }
            """.trimIndent()
        )

        val output = XrayCoreManager.buildRuntimeConfigJson(config, File("build/test-files/android-conflicts"), credentials)
        val inbounds = output.getJSONArray("inbounds")
        val socks = findInbound(inbounds, "flutter-vless-tun")
        val api = findInbound(inbounds, "flutter-vless-stats-in")
        val routingRules = output.getJSONObject("routing").getJSONArray("rules")
        val apiRule = routingRules.getJSONObject(0)

        assertEquals(10810, config.LOCAL_SOCKS5_PORT)
        assertEquals(10811, config.LOCAL_API_PORT)
        assertEquals("socks", socks.getString("protocol"))
        assertEquals(10810, socks.getInt("port"))
        assertEquals(0, countInboundsByProtocol(inbounds, "http"))
        assertEquals("dokodemo-door", api.getString("protocol"))
        assertEquals(10811, api.getInt("port"))
        assertEquals("flutter-vless-stats", apiRule.getString("outboundTag"))
        assertEquals("flutter-vless-stats-in", apiRule.getJSONArray("inboundTag").getString(0))
    }

    @Test
    fun buildRuntimeConfigJson_preservesUserSocksAndHttpAndAddsPrivateAdapter() {
        val config = XrayConfig(
            LOCAL_SOCKS5_PORT = 10807,
            LOCAL_HTTP_PORT = 10808,
            V2RAY_FULL_JSON_CONFIG = """
                {
                  "inbounds": [
                    { "tag": "socks", "protocol": "socks", "listen": "127.0.0.1", "port": 10807 },
                    { "tag": "http", "protocol": "http", "listen": "127.0.0.1", "port": 10808 }
                  ],
                  "outbounds": [
                    {
                      "tag": "proxy",
                      "protocol": "freedom"
                    }
                  ]
                }
            """.trimIndent()
        )

        val output = XrayCoreManager.buildRuntimeConfigJson(config, File("build/test-files/android-existing"), credentials)
        val inbounds = output.getJSONArray("inbounds")

        assertEquals(4, inbounds.length())
        assertEquals(2, countInboundsByProtocol(inbounds, "socks"))
        assertEquals(1, countInboundsByProtocol(inbounds, "http"))
        assertFalse(output.toString().contains("socks_1"))
        assertFalse(output.toString().contains("http_1"))
        assertEquals(JSONObject(config.V2RAY_FULL_JSON_CONFIG).getJSONArray("inbounds").toString(),
            JSONArray().put(inbounds.getJSONObject(0)).put(inbounds.getJSONObject(1)).toString())
        assertEquals(10809, config.LOCAL_SOCKS5_PORT)
    }

    @Test
    fun buildDelayConfigJson_reusesRuntimeNormalizationForHappJson() {
        val (output, socksPort) = XrayCoreManager.buildDelayConfigJson(
            """
                {
                  "dns": { "queryStrategy": "UseIPv4" },
                  "log": {
                    "access": "/Users/dev/Library/access.log",
                    "error": "/Users/dev/Library/error.log"
                  },
                  "inbounds": [
                    { "tag": "socks-in", "protocol": "socks", "port": 10808 }
                  ],
                  "outbounds": [
                    {
                      "tag": "proxy",
                      "protocol": "vless",
                      "settings": {
                        "vnext": [
                          {
                            "address": "reality.example.com",
                            "port": 443,
                            "users": [
                              {
                                "id": "22222222-2222-4222-8222-222222222222",
                                "encryption": "none",
                                "flow": "xtls-rprx-vision"
                              }
                            ]
                          }
                        ]
                      },
                      "streamSettings": {
                        "network": "tcp",
                        "security": "reality"
                      }
                    }
                  ]
                }
            """.trimIndent(),
            proxyPort = 19080,
            filesDir = File("build/test-files/android-delay"),
            credentials = credentials
        )
        val inbounds = output.getJSONArray("inbounds")
        val delaySocks = findInbound(inbounds, "flutter-vless-tun")
        val user = output
            .getJSONArray("outbounds")
            .getJSONObject(0)
            .getJSONObject("settings")
            .getJSONArray("vnext")
            .getJSONObject(0)
            .getJSONArray("users")
            .getJSONObject(0)

        assertEquals(19080, socksPort)
        assertEquals(19080, delaySocks.getInt("port"))
        assertEquals("none", user.getString("encryption"))
        assertEquals("xtls-rprx-vision", user.getString("flow"))
        assertEquals("none", output.getJSONObject("log").getString("access"))
        assertTrue(output.has("api"))
    }

    @Test
    fun buildDelayConfigJson_discardsCallerServicesWithoutChangingOutboundsOrNormalSession() {
        for ((apiKey, metricsKey) in listOf("api" to "metrics", "API" to "Metrics", "Api" to "METRICS", "api" to "Metric\u017f")) {
            val source = JSONObject().put("Inbounds", JSONArray().put(JSONObject()
                .put("protocol", "http").put("listen", "127.0.0.1").put("port", 18080)))
                .put(apiKey, JSONObject().put("tag", "caller-api").put("listen", "127.0.0.1:18081")
                    .put("services", JSONArray().put("StatsService")))
                .put(metricsKey, JSONObject().put("tag", "caller-metrics").put("listen", "127.0.0.1:18082"))
                .put("outbounds", JSONArray()
                    .put(JSONObject().put("tag", "caller-api").put("protocol", "freedom"))
                    .put(JSONObject().put("tag", "caller-metrics").put("protocol", "blackhole")))
            val original = source.toString()
            val (delay, port) = XrayCoreManager.buildDelayConfigJson(original, 19080,
                File("build/test-files/android-delay-services"), credentials)
            assertEquals(19080, port)
            assertFalse(delay.keys().asSequence().any { it.equals("metrics", ignoreCase = true) })
            assertFalse(delay.getJSONObject("api").has("listen"))
            assertFalse(delay.getJSONObject("api").getString("tag") == "caller-api")
            assertEquals(source.getJSONArray("outbounds").toString(), delay.getJSONArray("outbounds").toString())
            val inputs = delay.getJSONArray("inbounds")
            assertEquals(2, inputs.length()) // Owned SOCKS and native stats only.
            assertFalse((0 until inputs.length()).any { inputs.getJSONObject(it).getInt("port") == 18080 })

            val normal = XrayCoreManager.buildRuntimeConfigJson(XrayConfig(V2RAY_FULL_JSON_CONFIG = original),
                File("build/test-files/android-normal-services"), credentials)
            assertEquals(source.getJSONObject(metricsKey).toString(), normal.getJSONObject(metricsKey).toString())
            assertEquals(source.getJSONArray("outbounds").toString(), normal.getJSONArray("outbounds").toString())
            assertEquals(original, source.toString())
        }
    }

    @Test
    fun buildDelayConfigJson_rejectsAmbiguousServiceAliases() {
        for (fields in listOf(
            "\"api\":{},\"API\":{}",
            "\"metrics\":{},\"Metrics\":{}",
            "\"metrics\":{},\"Metric\u017f\":{}"
        )) {
            val original = """{$fields,"outbounds":[{"protocol":"freedom"}]}"""
            try {
                XrayCoreManager.buildDelayConfigJson(original, 19080,
                    File("build/test-files/android-delay-service-aliases"), credentials)
                org.junit.Assert.fail("Ambiguous native service fields must be rejected")
            } catch (_: IllegalArgumentException) { }
        }
    }

    @Test
    fun buildRuntimeConfigJson_normalizesXray26RuntimeAliases() {
        val filesDir = File("build/test-files/android-aliases")
        val config = XrayConfig(
            V2RAY_FULL_JSON_CONFIG = """
                {
                  "log": {
                    "access": "/Users/example/access.log",
                    "error": "/Users/example/error.log"
                  },
                  "inbounds": [],
                  "outbounds": [
                    {
                      "protocol": "vless",
                      "settings": {
                        "vnext": [
                          {
                            "address": "example.com",
                            "port": 443,
                            "users": [
                              {
                                "id": "11111111-1111-4111-8111-111111111111",
                                "encryption": "none"
                              }
                            ]
                          }
                        ]
                      },
                      "streamSettings": {
                        "network": "XHTTP",
                        "security": "tls",
                        "tlsSettings": {
                          "allowInsecure": false,
                          "serverName": "example.com"
                        },
                        "xHTTPSettings": {
                          "path": "/",
                          "mode": "auto"
                        },
                        "httpUpgradeSettings": {
                          "path": "/upgrade"
                        },
                        "splitHTTPSettings": {
                          "path": "/split"
                        }
                      }
                    }
                  ]
                }
            """.trimIndent()
        )

        val runtime = XrayCoreManager.buildRuntimeConfigJson(config, filesDir, credentials)
        val stream = runtime
            .getJSONArray("outbounds")
            .getJSONObject(0)
            .getJSONObject("streamSettings")

        assertEquals("xhttp", stream.getString("network"))
        assertNotNull(stream.optJSONObject("xhttpSettings"))
        assertNotNull(stream.optJSONObject("httpupgradeSettings"))
        assertNotNull(stream.optJSONObject("splithttpSettings"))
        assertFalse(stream.has("xHTTPSettings"))
        assertFalse(stream.has("httpUpgradeSettings"))
        assertFalse(stream.has("splitHTTPSettings"))
        assertFalse(stream.getJSONObject("tlsSettings").has("allowInsecure"))
        assertEquals("none", runtime.getJSONObject("log").getString("access"))
        assertEquals("none", runtime.getJSONObject("log").getString("error"))
    }

    private fun findInbound(inbounds: JSONArray, tag: String): JSONObject {
        for (i in 0 until inbounds.length()) {
            val inbound = inbounds.getJSONObject(i)
            if (inbound.optString("tag") == tag) {
                return inbound
            }
        }
        error("Inbound $tag not found in $inbounds")
    }

    private fun countInboundsByProtocol(inbounds: JSONArray, protocol: String): Int {
        var count = 0
        for (i in 0 until inbounds.length()) {
            if (inbounds.getJSONObject(i).optString("protocol") == protocol) {
                count++
            }
        }
        return count
    }

    private companion object {
        val credentials = LocalProxyCredentials("sessionuser", "sessionsecret")
        const val vlessEncryption =
            "mlkem768x25519plus.native.1rtt.100-500-2000.75-0-100.80-0-5000.AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    }
}
