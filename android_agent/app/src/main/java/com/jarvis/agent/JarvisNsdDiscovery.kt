package com.jarvis.agent

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo

/**
 * Automatic local Wi-Fi discovery for JARVIS Host using Android NSD / mDNS (_jarvis._tcp.).
 * Users never need to type an IP address, port, or pairing code.
 */
class JarvisNsdDiscovery(context: Context) {
    private val nsdManager = context.getSystemService(Context.NSD_SERVICE) as NsdManager
    private var discoveryListener: NsdManager.DiscoveryListener? = null

    companion object {
        const val SERVICE_TYPE = "_jarvis._tcp."
    }

    fun startDiscovery(
        onHostFound: (name: String, hostIp: String, port: Int) -> Unit,
        onError: (String) -> Unit
    ) {
        stopDiscovery()
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(serviceType: String) {}
            override fun onServiceLost(serviceInfo: NsdServiceInfo) {}
            override fun onDiscoveryStopped(serviceType: String) {}

            override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                if (serviceInfo.serviceType.contains("_jarvis._tcp")) {
                    nsdManager.resolveService(serviceInfo, object : NsdManager.ResolveListener {
                        override fun onResolveFailed(info: NsdServiceInfo, errorCode: Int) {
                            onError("Failed to resolve JARVIS host ($errorCode)")
                        }

                        override fun onServiceResolved(info: NsdServiceInfo) {
                            val ip = info.host?.hostAddress ?: return
                            onHostFound(info.serviceName, ip, info.port)
                        }
                    })
                }
            }

            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                onError("NSD discovery failed to start ($errorCode)")
            }

            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {
                onError("NSD discovery failed to stop ($errorCode)")
            }
        }
        discoveryListener = listener
        nsdManager.discoverServices(SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
    }

    fun stopDiscovery() {
        discoveryListener?.let {
            try {
                nsdManager.stopServiceDiscovery(it)
            } catch (_: Exception) {
                // Already stopped
            }
        }
        discoveryListener = null
    }
}
