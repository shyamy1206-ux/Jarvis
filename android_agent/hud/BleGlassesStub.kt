package com.jarvis.agent.hud

import java.nio.charset.StandardCharsets

/**
 * Low-level BLE GATT write abstraction so real Android BluetoothGatt transport
 * can be plugged into [BleGlassesStub] later without changing any Brain code.
 */
interface BleGattTransport {
    val isConnected: Boolean
    fun connect(deviceAddress: String): Boolean
    fun disconnect()
    fun writeCharacteristic(serviceUuid: String, characteristicUuid: String, packet: ByteArray): Boolean
}

/**
 * Default no-op hardware transport recording outbound BLE GATT packets until
 * physical Lua/micro-OLED smart glasses are paired.
 */
class LoggingBleGattTransport : BleGattTransport {
    override var isConnected: Boolean = false
        private set

    val writtenPackets: MutableList<ByteArray> = mutableListOf()

    override fun connect(deviceAddress: String): Boolean {
        isConnected = true
        return true
    }

    override fun disconnect() {
        isConnected = false
    }

    override fun writeCharacteristic(
        serviceUuid: String,
        characteristicUuid: String,
        packet: ByteArray
    ): Boolean {
        if (!isConnected) return false
        writtenPackets.add(packet.copyOf())
        return true
    }
}

/**
 * Bluetooth LE smart-glasses adapter stub ready for open-source Lua/micro-OLED
 * hardware (e.g., Brilliant Labs Frame / Monocle).
 *
 * Encapsulates:
 *  - BLE GATT service & characteristic UUIDs
 *  - Lua micro-OLED display command synthesis (`frame.display.text` + `frame.display.show`)
 *  - ATT MTU-safe packet chunking with sequence headers
 */
class BleGlassesStub(
    private val deviceAddress: String = DEFAULT_DEVICE_ADDRESS,
    private val mtuBytes: Int = DEFAULT_MTU_BYTES,
    private val transport: BleGattTransport = LoggingBleGattTransport(),
    private val serviceUuid: String = FRAME_SERVICE_UUID,
    private val txCharacteristicUuid: String = FRAME_TX_CHAR_UUID
) : HudDisplayAdapter {

    override val adapterName: String = "ble_glasses_stub"

    override val isConnected: Boolean
        get() = transport.isConnected

    var lastLuaCommand: String = ""
        private set

    var lastPackets: List<ByteArray> = emptyList()
        private set

    /** Maximum usable payload bytes per BLE GATT write after ATT + frame headers. */
    val maxChunkBytes: Int
        get() = (mtuBytes - ATT_HEADER_BYTES - PACKET_HEADER_BYTES).coerceAtLeast(MIN_CHUNK_BYTES)

    override fun connect(): Boolean = transport.connect(deviceAddress)

    override fun disconnect() {
        transport.disconnect()
    }

    override fun render(card: HudCard) {
        val luaCommand = buildLuaDisplayCommand(card)
        lastLuaCommand = luaCommand
        val packets = chunkLuaCommand(luaCommand)
        lastPackets = packets
        if (!transport.isConnected) return
        for (packet in packets) {
            transport.writeCharacteristic(serviceUuid, txCharacteristicUuid, packet)
        }
    }

    override fun clear() {
        render(HudCard.blank(HudMode.MINIMAL_ALERT))
    }

    /**
     * Converts a 3-line [HudCard] into a compact Lua script suitable for
     * open-source micro-OLED glasses running a Lua REPL over BLE GATT.
     */
    fun buildLuaDisplayCommand(card: HudCard): String {
        if (card.isBlank) {
            return "frame.display.clear();frame.display.show()"
        }
        val color = if (card.isUrgent || card.kind == HudCardKind.ALERT) "RED" else "WHITE"
        val sb = StringBuilder()
        sb.append("frame.display.clear()")
        card.clampedLines().forEachIndexed { idx, line ->
            val escaped = escapeLuaString(line)
            val yPx = BASE_Y_PX + idx * LINE_HEIGHT_PX
            val lineColor = if (idx == 0 && color == "WHITE") "BLUE" else color
            sb.append(";frame.display.text(\"")
                .append(escaped)
                .append("\",")
                .append(MARGIN_X_PX)
                .append(",")
                .append(yPx)
                .append(",{color=\"")
                .append(lineColor)
                .append("\"})")
        }
        sb.append(";frame.display.show()")
        return sb.toString()
    }

    /**
     * Splits a UTF-8 Lua command into ATT MTU-safe BLE GATT packets:
     *   [0]: frame type byte (0x01 = Lua command)
     *   [1]: chunk index (0..255)
     *   [2]: total chunks (1..255)
     *   [3..N]: UTF-8 payload slice
     */
    fun chunkLuaCommand(luaCommand: String, chunkSize: Int = maxChunkBytes): List<ByteArray> {
        val safeChunkSize = chunkSize.coerceAtLeast(MIN_CHUNK_BYTES)
        val raw = luaCommand.toByteArray(StandardCharsets.UTF_8)
        if (raw.isEmpty()) {
            return listOf(byteArrayOf(FRAME_TYPE_LUA, 0, 1))
        }
        val totalChunks = ((raw.size + safeChunkSize - 1) / safeChunkSize).coerceAtMost(255)
        val packets = mutableListOf<ByteArray>()
        var offset = 0
        var index = 0
        while (offset < raw.size && index < totalChunks) {
            val end = (offset + safeChunkSize).coerceAtMost(raw.size)
            val sliceLen = end - offset
            val packet = ByteArray(PACKET_HEADER_BYTES + sliceLen)
            packet[0] = FRAME_TYPE_LUA
            packet[1] = index.toByte()
            packet[2] = totalChunks.toByte()
            System.arraycopy(raw, offset, packet, PACKET_HEADER_BYTES, sliceLen)
            packets.add(packet)
            offset = end
            index += 1
        }
        return packets
    }

    private fun escapeLuaString(input: String): String =
        input
            .replace("\\", "\\\\")
            .replace("\"", "\\\"")
            .replace("\n", " ")
            .replace("\r", " ")

    companion object {
        const val DEFAULT_DEVICE_ADDRESS = "00:00:00:00:00:00"
        const val DEFAULT_MTU_BYTES = 247
        const val ATT_HEADER_BYTES = 3
        const val PACKET_HEADER_BYTES = 3
        const val MIN_CHUNK_BYTES = 14
        const val FRAME_TYPE_LUA: Byte = 0x01

        // Brilliant Labs Frame-compatible BLE GATT UUIDs
        const val FRAME_SERVICE_UUID = "7a230001-5475-a6a4-654c-8431f6ad49c4"
        const val FRAME_TX_CHAR_UUID = "7a230002-5475-a6a4-654c-8431f6ad49c4"
        const val FRAME_RX_CHAR_UUID = "7a230003-5475-a6a4-654c-8431f6ad49c4"

        private const val MARGIN_X_PX = 16
        private const val BASE_Y_PX = 40
        private const val LINE_HEIGHT_PX = 44
    }
}
