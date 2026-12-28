// Copyright (c) 2024-2026 13FOX Studio / tfox.dev.
// SPDX-License-Identifier: MIT

package com.github.tfox.flutter_vless

import android.Manifest
import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.VpnService
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ResultReceiver
import androidx.core.app.ActivityCompat
import com.github.tfox.flutter_vless.xray.core.AndroidCoreInspection
import com.github.tfox.flutter_vless.xray.core.XrayCoreManager
import com.github.tfox.flutter_vless.xray.dto.XrayConfig
import com.github.tfox.flutter_vless.xray.service.XrayVPNService
import com.github.tfox.flutter_vless.xray.service.NativeOptionsStore
import com.github.tfox.flutter_vless.xray.service.NativeVlessOptions
import com.github.tfox.flutter_vless.xray.core.XrayDiagnosticsStore
import com.github.tfox.flutter_vless.xray.core.PreparationReport
import com.github.tfox.flutter_vless.xray.core.PreparationStage
import com.google.gson.Gson
import com.github.tfox.flutter_vless.xray.utils.AppConfigs
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.embedding.engine.plugins.activity.ActivityAware
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.PluginRegistry
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.util.ArrayList
import java.util.concurrent.Executors

/**
 * Main entry point for the Flutter Vless plugin on Android.
 * 
 * This class handles communication between Flutter (Dart) and Android (Kotlin) using MethodChannels.
 * It is responsible for:
 * 1. Receiving commands from Flutter (start, stop, get delay, etc.).
 * 2. managing permissions (VPN, Notifications).
 * 3. Starting the [XrayVPNService] to run the VPN or Proxy.
 * 4. Sending status updates and traffic statistics back to Flutter via EventChannel.
 */
class FlutterVlessPlugin : FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler,
    PluginRegistry.ActivityResultListener, PluginRegistry.RequestPermissionsResultListener {

    private val executor = Executors.newSingleThreadExecutor()
    private lateinit var vpnControlMethod: MethodChannel
    private lateinit var vpnStatusEvent: EventChannel
    private var vpnStatusSink: EventChannel.EventSink? = null
    private var activityBinding: ActivityPluginBinding? = null
    private val activity: Activity? get() = activityBinding?.activity
    private var xrayReceiver: BroadcastReceiver? = null
    private class PermissionRequest(val result: MethodChannel.Result, val code: Int) {
        var awaitingNotifications = false
    }
    private var pendingPermission: PermissionRequest? = null
    private var optionsRequest = 0L
    private lateinit var context: Context

    companion object {
        // Activity callbacks run on the main thread. Rotate within the low 16 bits
        // so a late result after Stop or detach cannot approve the next request.
        private var nextPermissionCode = 0x5600
    }

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        context = binding.applicationContext
        // Channel for method calls (startVless, stopVless, etc.)
        vpnControlMethod = MethodChannel(binding.binaryMessenger, "flutter_vless")
        // Channel for streaming status updates (Connected, Disconnected, Traffic stats)
        vpnStatusEvent = EventChannel(binding.binaryMessenger, "flutter_vless/status")

        vpnControlMethod.setMethodCallHandler(this)
        vpnStatusEvent.setStreamHandler(object : EventChannel.StreamHandler {
            override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                vpnStatusSink = events
                registerReceiver()
            }

            override fun onCancel(arguments: Any?) {
                vpnStatusSink = null
                unregisterReceiver()
            }
        })
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "getCapabilities" -> {
                val handler = Handler(Looper.getMainLooper())
                var completed = false
                fun respond() {
                    if (completed) return
                    completed = true
                    executor.execute {
                        val supported = XrayCoreManager.supportsBalancerDiagnostics(context)
                        handler.post { result.success(NativeQuickAccess.capabilities() + ("balancerSelections" to supported)) }
                    }
                }
                val intent = Intent(context,XrayVPNService::class.java).setAction(XrayVPNService.ACTION_QUERY_SYSTEM_STATE)
                    .putExtra("receiver",object : ResultReceiver(handler) {
                        override fun onReceiveResult(code: Int, data: Bundle?) {
                            AppConfigs.ALWAYS_ON_ENABLED = data?.getBoolean("alwaysOn") == true
                            AppConfigs.LOCKDOWN_ENABLED = data?.getBoolean("lockdown") == true
                            respond()
                        }
                    })
                try { context.startService(intent); handler.postDelayed({ respond() },2000) }
                catch (_: Exception) { respond() }
            }
            "requestAddQuickTile" -> NativeQuickAccess.addTile(context,activity,result)
            "clearQuickAccessProfile" -> {
                val intent = Intent(context,XrayVPNService::class.java).setAction(XrayVPNService.ACTION_CLEAR_QUICK_ACCESS)
                    .putExtra("receiver",object : ResultReceiver(Handler(Looper.getMainLooper())) {
                        override fun onReceiveResult(code: Int, data: Bundle?) { result.success(null) }
                    })
                try { context.startService(intent) }
                catch (_: Exception) { result.error("QUICK_ACCESS_UNAVAILABLE","Cannot clear the retained profile in the background",null) }
            }
            "getCoreCapabilities" -> inspectCore(result, emptyMap()) { AndroidCoreInspection.capabilities(context) }
            "validateProfile" -> {
                val arguments = call.arguments as? Map<*, *>
                val config = arguments?.get("config") as? String
                val geoDirectory = arguments?.get("geo_assets_directory")
                val certificateDirectory = arguments?.get("certificate_assets_directory")
                if (config == null || geoDirectory != null && geoDirectory !is String ||
                    certificateDirectory != null && certificateDirectory !is String) {
                    result.success(mapOf("status" to "invalid", "stage" to "prepare"))
                    return
                }
                inspectCore(result, mapOf("status" to "unavailable")) {
                    AndroidCoreInspection.validate(context, config, geoDirectory as? String, certificateDirectory as? String)
                }
            }
            "getSecurityCapabilities" -> result.success(mapOf("androidProxyDns" to true, "iosKeychainReference" to false,
                "certificateAssetsDirectory" to true, "vpnRouting" to true))
            "startVless" -> {
                val certificateArgument = call.argument<Any>("certificate_assets_directory")
                if (certificateArgument != null && certificateArgument !is String) {
                    result.error("INVALID_CONFIG", "Certificate asset directory must be a string", mapOf("stage" to "prepare"))
                    return
                }
                // 1. Parse configuration from Flutter
                val config = XrayConfig()
                config.PLUGIN_OPTIONS_JSON = Gson().toJson(NativeOptionsStore(context).read())
                config.REMARK = call.argument("remark") ?: ""
                config.ANDROID_DNS_POLICY = call.argument("android_dns_policy") ?: "config"
                config.ANDROID_DNS_PROXY_OUTBOUND_TAG = call.argument("android_dns_proxy_outbound_tag")
                config.PROXY_ONLY = call.argument<Boolean>("proxy_only") == true
                val mode = call.argument<Any>("mode")
                if (mode != null && mode != (if (config.PROXY_ONLY) "localProxy" else "vpn")) {
                    result.error("UNSUPPORTED_MODE", "Unsupported or inconsistent connection mode", null)
                    return
                }
                try {
                    config.VPN_ROUTING_SELECTION_JSON = com.github.tfox.flutter_vless.xray.service.NativeRoutingSelection.encode(
                        call.argument<Any>("vpn_routing"), config.PROXY_ONLY)
                } catch (_: Exception) {
                    result.error("INVALID_CONFIG", "Invalid VPN routing selection", mapOf("stage" to "prepare"))
                    return
                }
                config.V2RAY_FULL_JSON_CONFIG = call.argument("config") ?: ""
                config.GEO_ASSETS_DIRECTORY = call.argument("geo_assets_directory")
                config.CERTIFICATE_ASSETS_DIRECTORY = certificateArgument as? String
                config.BLOCKED_APPS = call.argument<ArrayList<String>>("blocked_apps") ?: ArrayList()
                config.BYPASS_SUBNETS = call.argument<ArrayList<String>>("bypass_subnets") ?: ArrayList()
                config.NOTIFICATION_DISCONNECT_BUTTON_NAME = call.argument("notificationDisconnectButtonName") ?: "Disconnect"
                
                // 2. Handle custom notification icon if set via initializeVless
                if (AppConfigs.NOTIFICATION_ICON_RESOURCE_NAME.isNotEmpty() && AppConfigs.NOTIFICATION_ICON_RESOURCE_TYPE.isNotEmpty()) {
                    config.NOTIFICATION_ICON_RESOURCE_NAME = AppConfigs.NOTIFICATION_ICON_RESOURCE_NAME
                    config.NOTIFICATION_ICON_RESOURCE_TYPE = AppConfigs.NOTIFICATION_ICON_RESOURCE_TYPE
                    val resId = context.resources.getIdentifier(
                        AppConfigs.NOTIFICATION_ICON_RESOURCE_NAME, 
                        AppConfigs.NOTIFICATION_ICON_RESOURCE_TYPE, 
                        context.packageName
                    )
                    config.APPLICATION_ICON = resId
                }

                // 3. Determine connection mode (VPN vs Proxy Only)
                if (config.PROXY_ONLY) {
                    AppConfigs.V2RAY_CONNECTION_MODE = AppConfigs.V2RAY_CONNECTION_MODES.PROXY_ONLY
                } else {
                    AppConfigs.V2RAY_CONNECTION_MODE = AppConfigs.V2RAY_CONNECTION_MODES.VPN_TUN
                }

                // 4. Try to parse the server address to exclude it from VPN routing (avoid loop)
                try {
                    val jsonConfig = org.json.JSONObject(config.V2RAY_FULL_JSON_CONFIG)
                    val outbounds = jsonConfig.optJSONArray("outbounds")
                    if (outbounds != null && outbounds.length() > 0) {
                        val firstOutbound = outbounds.getJSONObject(0)
                        val settings = firstOutbound.optJSONObject("settings")
                        val vnext = settings?.optJSONArray("vnext")
                        if (vnext != null && vnext.length() > 0) {
                            val server = vnext.getJSONObject(0)
                            config.CONNECTED_V2RAY_SERVER_ADDRESS = server.optString("address", "")
                            config.CONNECTED_V2RAY_SERVER_PORT = server.optInt("port", 0).toString()
                        } else if (settings != null) {
                            config.CONNECTED_V2RAY_SERVER_ADDRESS = settings.optString("address", "")
                            config.CONNECTED_V2RAY_SERVER_PORT = settings.optInt("port", 0).toString()
                        }
                    }
                } catch (e: Exception) {
                    // Ignore parsing errors, fallback to not excluding IP
                }

                try { XrayCoreManager.validateConfiguration(config) }
                catch (_: Exception) {
                    result.error("INVALID_CONFIG", "VPN configuration or local inbound policy is incompatible", mapOf("stage" to "prepare"))
                    return
                }

                // 5. Start the XrayVPNService
                // We pass the config and PROXY_ONLY flag via Intent extras
                val intent = Intent(context, XrayVPNService::class.java)
                intent.putExtra("COMMAND", AppConfigs.V2RAY_SERVICE_COMMANDS.START_SERVICE)
                intent.putExtra("V2RAY_CONFIG", config)
                intent.putExtra("PROXY_ONLY", config.PROXY_ONLY)
                intent.putExtra("start_receiver", object : ResultReceiver(Handler(Looper.getMainLooper())) {
                    override fun onReceiveResult(resultCode: Int, resultData: Bundle?) {
                        if (resultCode == 0) result.success(PreparationReport.fromBundle(resultData)?.let { mapOf("preparationReport" to it.asMap()) })
                        else result.error("INVALID_CONFIG", "VPN configuration could not be prepared or admitted", PreparationStage.details(resultData))
                    }
                })
                
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            }
            "stopVless" -> {
                finishPermission(false)
                val intent = Intent(context, XrayVPNService::class.java)
                intent.putExtra("COMMAND", AppConfigs.V2RAY_SERVICE_COMMANDS.STOP_SERVICE)
                intent.putExtra("stop_receiver",object : ResultReceiver(Handler(Looper.getMainLooper())) {
                    override fun onReceiveResult(code: Int,data: Bundle?) {
                        if (code == 0) result.success(null)
                        else result.error("ALWAYS_ON_MANAGED","Disable system Always-on VPN before stopping this session",null)
                    }
                })
                context.startService(intent)
            }
            "initializeVless" -> {
                val options = try {
                    NativeVlessOptions.parse(call.argument<Map<*, *>>("options")).also { it.validateAndroid(Build.VERSION.SDK_INT) }
                } catch (_: Exception) {
                    result.error("INVALID_OPTIONS","Invalid or unsupported native options",null)
                    return
                }
                val store = NativeOptionsStore(context)
                val previous = store.read()
                val request = ++optionsRequest
                fun commit() {
                    if (optionsRequest != request) {
                        result.error("OPTIONS_SAVE_FAILED", "Native options were superseded", null)
                        return
                    }
                    try {
                        store.write(options)
                        XrayDiagnosticsStore.configure(context.filesDir,options.diagnostics)
                    } catch (_: Exception) {
                        runCatching { store.write(previous); XrayDiagnosticsStore.configure(context.filesDir,previous.diagnostics) }
                        result.error("OPTIONS_SAVE_FAILED","Could not save native options",null); return
                    }
                    if (!options.quickAccess.enabled) {
                        NativeQuickAccess.profile(context).disarm()
                        // Serialize a second clear after any already-running daemon save.
                        runCatching { context.startService(Intent(context, XrayVPNService::class.java).setAction(XrayVPNService.ACTION_CLEAR_QUICK_ACCESS)) }
                    }
                    NativeQuickAccess.refresh(context)
                    val iconResourceName = call.argument<String>("notificationIconResourceName")
                    val iconResourceType = call.argument<String>("notificationIconResourceType")
                    if (iconResourceName != null && iconResourceType != null) {
                        AppConfigs.NOTIFICATION_ICON_RESOURCE_NAME = iconResourceName
                        AppConfigs.NOTIFICATION_ICON_RESOURCE_TYPE = iconResourceType
                    }
                    result.success(null)
                }
                if (previous.diagnostics.collectsBalancerSelections && !options.diagnostics.collectsBalancerSelections) {
                    requestServiceCommand(XrayVPNService.ACTION_DISABLE_BALANCER_SELECTIONS) { code, _ ->
                        if (code == 0) commit()
                        else result.error("OPTIONS_SAVE_FAILED", "Could not clear active balancer diagnostics", null)
                    }
                } else {
                    commit()
                }
            }
            "getServerDelay" -> {
                val certificateArgument = call.argument<Any>("certificate_assets_directory")
                if (certificateArgument != null && certificateArgument !is String) {
                    result.error("INVALID_CONFIG", "Certificate asset directory must be a string", null)
                    return
                }
                // Measures delay (ping) to a target URL using a specific config (without connecting)
                android.util.Log.d("FlutterVlessPlugin", "getServerDelay called")
                val configJson = call.argument<String>("config")
                val url = call.argument<String>("url") ?: "https://www.google.com"
                val geoAssetsDirectory = call.argument<String>("geo_assets_directory")
                val certificateAssetsDirectory = certificateArgument as? String
                
                if (configJson == null) {
                    result.error("INVALID_CONFIG", "Config is null", null)
                    return
                }
                
                val currentActivity = activity
                if (currentActivity == null) {
                    result.error("NO_ACTIVITY", "Activity is null", null)
                    return
                }
                
                executor.execute {
                    val delay = XrayCoreManager.getServerDelay(currentActivity, configJson, url, geoAssetsDirectory, certificateAssetsDirectory)
                    currentActivity.runOnUiThread {
                        result.success(delay)
                    }
                }
            }
            "getConnectedServerDelay" -> {
                // Measures delay through the CURRENTLY active connection
                val url = call.argument<String>("url") ?: "https://www.google.com"
                val currentActivity = activity
                if (currentActivity == null) {
                    result.error("NO_ACTIVITY", "Activity is null", null)
                    return
                }
                val handler = Handler(Looper.getMainLooper())
                var completed = false
                val timeout = Runnable { if (!completed) { completed = true; result.success(-1L) } }
                handler.postDelayed(timeout, 15000)
                val intent = Intent(context, XrayVPNService::class.java).setAction(XrayVPNService.ACTION_MEASURE_DELAY)
                intent.putExtra("url", url)
                intent.putExtra("receiver", object : ResultReceiver(handler) {
                    override fun onReceiveResult(resultCode: Int, resultData: Bundle?) {
                        if (!completed) {
                            completed = true; handler.removeCallbacks(timeout)
                            result.success(resultData?.getLong("delay", -1L) ?: -1L)
                        }
                    }
                })
                context.startService(intent)
            }
            "getCoreVersion" -> {
                // Returns the version of the underlying libxray.so
                executor.submit {
                    try {
                        val nativeLibraryDir = context.applicationInfo.nativeLibraryDir
                        val xrayExecutable = File(nativeLibraryDir, "libxray.so")
                        if (xrayExecutable.exists()) {
                            val p = Runtime.getRuntime().exec(arrayOf(xrayExecutable.absolutePath, "-version"))
                            val reader = BufferedReader(InputStreamReader(p.inputStream))
                            val version = reader.readLine()
                            result.success(version)
                        } else {
                            result.success("Xray not found")
                        }
                    } catch (e: Exception) {
                        result.success("Version unavailable")
                    }
                }
            }
            "getProviderDebugSnapshot" -> {
                result.success(XrayCoreManager.getProviderDebugSnapshot(context))
            }
            "getLocalProxy" -> requestServiceCommand(XrayVPNService.ACTION_LOCAL_PROXY) { code, data ->
                val port = data?.getInt("port") ?: 0
                val host = data?.getString("host")
                result.success(if (code == 0 && host != null && port in 1..65535)
                    mapOf("host" to host, "port" to port, "protocol" to "socks") else null)
            }
            "getBalancerSelections" -> {
                val store = NativeOptionsStore(context)
                if (!store.read().diagnostics.collectsBalancerSelections) {
                    result.success("")
                } else requestServiceCommand(XrayVPNService.ACTION_BALANCER_SELECTIONS) { code, data ->
                    result.success(if (code == 0 && store.read().diagnostics.collectsBalancerSelections)
                        data?.getString("rows").orEmpty() else "")
                }
            }
            "requestPermission" -> requestPermission(result)
            else -> result.notImplemented()
        }
    }

    /**
     * Registers a BroadcastReceiver to listen for updates from XrayVPNService.
     * This allows us to receive state changes (Connected/Disconnected) and traffic stats.
     */
    private fun requestServiceCommand(action: String, respond: (Int, Bundle?) -> Unit) {
        val handler = Handler(Looper.getMainLooper())
        var completed = false
        fun finish(code: Int, data: Bundle?) {
            if (!completed) { completed = true; respond(code, data) }
        }
        val timeout = Runnable { finish(1, null) }
        val intent = Intent(context, XrayVPNService::class.java).setAction(action)
            .putExtra("receiver", object : ResultReceiver(handler) {
                override fun onReceiveResult(code: Int, data: Bundle?) {
                    handler.removeCallbacks(timeout)
                    finish(code, data)
                }
            })
        try {
            context.startService(intent)
            handler.postDelayed(timeout, 3000)
        } catch (_: Exception) { finish(1, null) }
    }

    private fun registerReceiver() {
        if (activity == null) return
        if (xrayReceiver == null) {
            xrayReceiver = object : BroadcastReceiver() {
                override fun onReceive(context: Context?, intent: Intent?) {
                    if (intent == null || vpnStatusSink == null) return
                    val state = intent.getSerializableExtra("STATE") as? AppConfigs.V2RAY_STATES
                    val duration = intent.getStringExtra("DURATION")
                    val uploadSpeed = intent.getLongExtra("UPLOAD_SPEED", 0)
                    val downloadSpeed = intent.getLongExtra("DOWNLOAD_SPEED", 0)
                    val uploadTraffic = intent.getLongExtra("UPLOAD_TRAFFIC", 0)
                    val downloadTraffic = intent.getLongExtra("DOWNLOAD_TRAFFIC", 0)

                    val stateName = when (state) {
                        AppConfigs.V2RAY_STATES.V2RAY_CONNECTED -> "CONNECTED"
                        AppConfigs.V2RAY_STATES.V2RAY_CONNECTING -> "CONNECTING"
                        else -> "DISCONNECTED"
                    }

                    val data = ArrayList<String>()
                    data.add(duration ?: "0")
                    data.add(uploadSpeed.toString())
                    data.add(downloadSpeed.toString())
                    data.add(uploadTraffic.toString())
                    data.add(downloadTraffic.toString())
                    data.add(stateName)

                    vpnStatusSink?.success(data)
                }
            }
        }
        val filter = IntentFilter(AppConfigs.V2RAY_CONNECTION_INFO)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            activity?.registerReceiver(xrayReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            activity?.registerReceiver(xrayReceiver, filter)
        }
    }

    private fun unregisterReceiver() {
        if (activity != null && xrayReceiver != null) {
            try {
                activity?.unregisterReceiver(xrayReceiver)
            } catch (e: Exception) {
                // ignore
            }
            xrayReceiver = null
        }
    }

    private fun inspectCore(result: MethodChannel.Result, unavailable: Map<String, Any>, run: () -> Map<String, Any>) {
        val handler = Handler(Looper.getMainLooper())
        try {
            executor.execute {
                val response = try { run() } catch (_: Exception) { unavailable }
                handler.post { result.success(response) }
            }
        } catch (_: java.util.concurrent.RejectedExecutionException) {
            result.success(unavailable)
        }
    }

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        onDetachedFromActivity()
        vpnControlMethod.setMethodCallHandler(null)
        vpnStatusEvent.setStreamHandler(null)
        // A detached engine has no consumer for queued probes. Interrupt active
        // delay work so its owned sockets, Core and private file are reaped.
        executor.shutdownNow()
    }

    override fun onAttachedToActivity(binding: ActivityPluginBinding) {
        activityBinding = binding
        binding.addActivityResultListener(this)
        binding.addRequestPermissionsResultListener(this)
        if (vpnStatusSink != null) registerReceiver()
    }

    override fun onDetachedFromActivityForConfigChanges() {
        unregisterReceiver()
        activityBinding?.removeActivityResultListener(this)
        activityBinding?.removeRequestPermissionsResultListener(this)
        activityBinding = null
    }

    override fun onReattachedToActivityForConfigChanges(binding: ActivityPluginBinding) {
        onAttachedToActivity(binding)
    }

    override fun onDetachedFromActivity() {
        onDetachedFromActivityForConfigChanges()
        finishPermission(false)
    }

    private fun finishPermission(allowed: Boolean) {
        val request = pendingPermission ?: return
        pendingPermission = null
        request.result.success(allowed)
    }

    private fun requestPermission(result: MethodChannel.Result) {
        if (pendingPermission != null) {
            result.error("PERMISSION_IN_PROGRESS", "VPN permission is already being requested", null)
            return
        }
        if (activity == null) {
            result.error("NO_ACTIVITY", "VPN permission requires an attached Activity", null)
            return
        }
        val request = PermissionRequest(result, nextPermissionCode)
        nextPermissionCode = if (nextPermissionCode == 0x7fff) 0x5600 else nextPermissionCode + 1
        pendingPermission = request
        prepareVpn(request, askNotifications = true)
    }

    private fun prepareVpn(request: PermissionRequest, askNotifications: Boolean) {
        val host = activity ?: return finishPermission(false)
        try {
            val consent = VpnService.prepare(host) ?: return finishPermission(true)
            // Never stack system dialogs. Notification permission is optional
            // and a prepared VPN must reconnect without asking for it again.
            if (askNotifications && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                ActivityCompat.checkSelfPermission(host, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                request.awaitingNotifications = true
                ActivityCompat.requestPermissions(host, arrayOf(Manifest.permission.POST_NOTIFICATIONS), request.code)
            } else {
                host.startActivityForResult(consent, request.code)
            }
        } catch (_: Exception) {
            pendingPermission = null
            request.result.error("PERMISSION_UNAVAILABLE", "Cannot request VPN permission", null)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray): Boolean {
        val request = pendingPermission ?: return false
        if (request.code != requestCode || !request.awaitingNotifications) return false
        if (permissions.isNotEmpty() && permissions.singleOrNull() != Manifest.permission.POST_NOTIFICATIONS) return false
        request.awaitingNotifications = false
        // Grant, denial and dismissal all continue with a fresh VPN check.
        prepareVpn(request, askNotifications = false)
        return true
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean {
        val request = pendingPermission ?: return false
        if (request.code != requestCode || request.awaitingNotifications) return false
        val host = activity
        finishPermission(resultCode == Activity.RESULT_OK && host != null &&
            runCatching { VpnService.prepare(host) == null }.getOrDefault(false))
        return true
    }
}
