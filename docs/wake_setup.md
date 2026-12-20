# Wake-on-LAN (WoL) Setup Guide for Windows

Use this guide to let the JARVIS wristband (double-press PTT) or Android app (**Wake PC** button) wake your Windows laptop remotely.

## 1. Find Your Laptop's MAC Address (PowerShell)

Run this command in Windows PowerShell to list your active network adapters and their MAC addresses:

```powershell
Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } | Format-Table Name, InterfaceDescription, MacAddress -AutoSize
```

Copy the `MacAddress` value (for example, `A4-BB-6D-12-34-56`).
You can also note your local subnet broadcast IP (for example, `192.168.1.255`):

```powershell
Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceAlias -notlike '*Loopback*' } | Format-Table InterfaceAlias, IPAddress, PrefixLength -AutoSize
```

## 2. Enable Wake-on-LAN in Windows Device Manager

1. Press `Win + X` and select **Device Manager**.
2. Expand **Network adapters**.
3. Right-click your Ethernet or Wi-Fi adapter and choose **Properties**.
4. Open the **Power Management** tab and check:
   - **Allow this device to wake the computer**
   - **Only allow a magic packet to wake the computer**
5. Open the **Advanced** tab and look for **Wake on Magic Packet** (or **Shutdown Wake-On-Lan**) and set it to **Enabled**.
6. Click **OK** to save.

> **Note:** Many laptops support Wake-on-LAN most reliably over **Ethernet** (and while plugged into power). Wi-Fi WoL depends on your wireless card and BIOS/UEFI settings.

## 3. Enable Wake-on-LAN in BIOS/UEFI

1. Restart your laptop and enter BIOS/UEFI (usually `F2`, `F10`, `F12`, or `Del`).
2. Look under **Power Management** or **Advanced** for **Wake on LAN** / **Power On By PCI-E** and set it to **Enabled**.
3. Save and exit.

## 4. Test from PowerShell

Replace the MAC address and broadcast IP with yours:

```powershell
cd d:\Jarvis\jarvis
.\.venv\Scripts\Activate.ps1
python -c "from shared.wol import send_wake_packet; print(send_wake_packet('AA:BB:CC:DD:EE:FF', '192.168.1.255'))"
```

Once the laptop wakes and `brain.server` starts, `/health` returns `{"status": "ok", ...}` and your wristband buzzes twice / your Android app shows **PC Online**.
