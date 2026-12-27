package com.github.tfox.flutter_vless

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.VpnService
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.junit.Assert.*
import org.junit.Test
import org.mockito.Mockito

/** Drive the actual Flutter callbacks. The emulator test also exercises Android 13+ notification UI. */
class VpnPermissionChannelTest {
    private val plugin = FlutterVlessPlugin()
    private val activity = Mockito.mock(Activity::class.java)
    private val consent = Mockito.mock(Intent::class.java)
    private val launches = mutableListOf<Int>()

    private fun attach(host: Activity = activity, reattach: Boolean = false): ActivityPluginBinding {
        val binding = Mockito.mock(ActivityPluginBinding::class.java)
        Mockito.`when`(binding.activity).thenReturn(host)
        Mockito.doAnswer { launches += it.getArgument<Int>(1); null }.`when`(host)
            .startActivityForResult(Mockito.eq(consent), Mockito.anyInt())
        if (reattach) plugin.onReattachedToActivityForConfigChanges(binding)
        else plugin.onAttachedToActivity(binding)
        return binding
    }

    private fun request() = Mockito.mock(MethodChannel.Result::class.java).also {
        plugin.onMethodCall(MethodCall("requestPermission", null), it)
    }

    @Test fun requiresAnAttachedActivity() {
        Mockito.verify(request()).error(Mockito.eq("NO_ACTIVITY"), Mockito.anyString(), Mockito.isNull())
    }

    @Test fun overlappingCallsCannotReplaceTheActiveResultOrStartTwoDialogs() {
        attach()
        Mockito.mockStatic(VpnService::class.java).use { vpn ->
            vpn.`when`<Intent> { VpnService.prepare(activity) }.thenReturn(consent, null)
            val first = request()
            val second = request()
            assertEquals(1, launches.size)
            Mockito.verify(second).error(Mockito.eq("PERMISSION_IN_PROGRESS"), Mockito.anyString(), Mockito.isNull())
            val code = launches.single()
            assertFalse(plugin.onActivityResult(code + 1, Activity.RESULT_OK, null))
            Mockito.verifyNoInteractions(first)
            assertTrue(plugin.onActivityResult(code, Activity.RESULT_OK, null))
            assertFalse(plugin.onActivityResult(code, Activity.RESULT_OK, null))
            Mockito.verify(first).success(true)
            Mockito.verifyNoMoreInteractions(first, second)
            Mockito.verify(request()).success(true)
            assertEquals(1, launches.size)
        }
    }

    @Test fun denialFollowedByRetryCannotBeCompletedByALateGrant() {
        attach()
        Mockito.mockStatic(VpnService::class.java).use { vpn ->
            vpn.`when`<Intent> { VpnService.prepare(activity) }.thenReturn(consent)
            val first = request()
            val old = launches.single()
            assertTrue(plugin.onActivityResult(old, Activity.RESULT_CANCELED, null))
            Mockito.verify(first).success(false)
            val retry = request()
            assertFalse(plugin.onActivityResult(old, Activity.RESULT_OK, null))
            Mockito.verifyNoInteractions(retry)
            // VPN authorization may have moved to another app before the reply.
            assertTrue(plugin.onActivityResult(launches.last(), Activity.RESULT_OK, null))
            Mockito.verify(retry).success(false)
        }
    }

    @Test fun failedLaunchClearsTheRequestAndKeepsPlatformDetailsPrivate() {
        attach()
        Mockito.mockStatic(VpnService::class.java).use { vpn ->
            vpn.`when`<Intent> { VpnService.prepare(activity) }.thenReturn(consent, null)
            Mockito.doThrow(SecurityException("private platform details")).`when`(activity)
                .startActivityForResult(Mockito.eq(consent), Mockito.anyInt())
            val failed = request()
            Mockito.verify(failed).error("PERMISSION_UNAVAILABLE", "Cannot request VPN permission", null)
            Mockito.verifyNoMoreInteractions(failed)
            Mockito.verify(request()).success(true)
        }
    }

    @Test fun configurationChangeRetainsOnlyTheOutstandingRequest() {
        val original = attach()
        Mockito.mockStatic(VpnService::class.java).use { vpn ->
            vpn.`when`<Intent> { VpnService.prepare(activity) }.thenReturn(consent)
            val first = request()
            plugin.onDetachedFromActivityForConfigChanges()
            Mockito.verify(original).removeActivityResultListener(plugin)
            Mockito.verify(original).removeRequestPermissionsResultListener(plugin)
            Mockito.verifyNoInteractions(first)
            val replacement = Mockito.mock(Activity::class.java)
            attach(replacement, reattach = true)
            assertTrue(plugin.onActivityResult(launches.single(), Activity.RESULT_OK, null))
            vpn.verify { VpnService.prepare(replacement) }
            Mockito.verify(first).success(true)
            Mockito.verifyNoMoreInteractions(first)
        }
    }

    @Test fun detachmentCancelsTheConsentAndIgnoresItsResult() {
        attach()
        Mockito.mockStatic(VpnService::class.java).use { vpn ->
            vpn.`when`<Intent> { VpnService.prepare(activity) }.thenReturn(consent)
            val first = request()
            plugin.onDetachedFromActivity()
            Mockito.verify(first).success(false)
            assertFalse(plugin.onActivityResult(launches.single(), Activity.RESULT_OK, null))
            Mockito.verifyNoMoreInteractions(first)
        }
    }

    @Test fun stopCancelsConsentEvenIfAndroidLaterReturnsOk() {
        attach()
        val context = Mockito.mock(Context::class.java)
        FlutterVlessPlugin::class.java.getDeclaredField("context").apply { isAccessible = true }.set(plugin, context)
        Mockito.mockStatic(VpnService::class.java).use { vpn ->
            vpn.`when`<Intent> { VpnService.prepare(activity) }.thenReturn(consent)
            val first = request()
            plugin.onMethodCall(MethodCall("stopVless", null), Mockito.mock(MethodChannel.Result::class.java))
            Mockito.verify(first).success(false)
            assertFalse(plugin.onActivityResult(launches.single(), Activity.RESULT_OK, null))
            Mockito.verifyNoMoreInteractions(first)
        }
    }
}
