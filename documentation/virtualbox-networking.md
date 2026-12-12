# VirtualBox Networking Guide (Ubuntu Guest -> Windows-Hosted Backend)

## Why NAT Alone Cannot Reach a Windows-Hosted Backend
By default, VirtualBox attaches **Adapter 1 = NAT** and OpsGenie-Lite binds to **`127.0.0.1:8000`** (`API_HOST=127.0.0.1`).
1. Inside a NAT-only guest, `127.0.0.1` is the **Ubuntu VM itself**, not the Windows host.
2. `10.0.2.2` (VirtualBox's NAT gateway alias) only reaches services listening on Windows `127.0.0.1` in limited cases and does not provide clean two-way private LAN addressing or clear host/guest separation.
3. Binding the backend to `0.0.0.0` exposes it to every network Windows joins (e.g., public Wi-Fi). Instead, use a **Host-Only Adapter** (recommended) or **Bridged Adapter** on a trusted private network.

---

## Option A (Recommended): VirtualBox Host-Only Adapter + Keep NAT for Internet
Keep **Adapter 1 = NAT** (so Ubuntu keeps internet access for `apt` / `pip`), and add **Adapter 2 = Host-Only Adapter**.

### 1. Create / Verify Host-Only Network in VirtualBox (Windows Host)
1. Open **VirtualBox** -> **File** -> **Tools** -> **Network Manager** -> **Host-only Networks** tab.
2. Create or select **`VirtualBox Host-Only Ethernet Adapter`** (usually IPv4 `192.168.56.1`, mask `255.255.255.0`, DHCP Server enabled for `192.168.56.100–254`).
3. Power off the Ubuntu VM -> **Settings** -> **Network** -> **Adapter 2**:
   - Check **Enable Network Adapter**
   - **Attached to**: `Host-only Adapter`
   - **Name**: `VirtualBox Host-Only Ethernet Adapter`

### 2. Bind Backend Specifically to the Host-Only IP (Safe)
In `OpsGenie-Lite/.env` on Windows:
```env
API_HOST=192.168.56.1
API_PORT=8000
```
*(Or keep `127.0.0.1` when testing Windows-only, and switch `API_HOST=192.168.56.1` when running with the VM. Note: if you bind to `192.168.56.1`, point the Windows agent and `NEXT_PUBLIC_API_URL` in `frontend/.env.local` to `http://192.168.56.1:8000` as well, or run uvicorn on `192.168.56.1` and allow localhost via hosts/CORS.)*

Add a **scoped** Windows Defender Firewall rule (PowerShell as Administrator) that allows TCP 8000 **only** from the Host-Only subnet:
```powershell
New-NetFirewallRule -DisplayName "OpsGenie-Lite Host-Only API" `
  -Direction Inbound -Protocol TCP -LocalPort 8000 `
  -RemoteAddress 192.168.56.0/24 -Action Allow
```

### 3. Verify Connectivity from Ubuntu VM
Inside Ubuntu:
```bash
ip addr show                 # Confirm enp0s8 has a 192.168.56.x address
curl http://192.168.56.1:8000/api/v1/status
```
Expected response: JSON with `"service":"OpsGenie-Lite"` and `"storage_ok":true`.

### 4. Link Guest VM to Physical Host (`--host-machine-id`)
1. Start the **Windows agent** first and note its printed `machine_id` (e.g., `m-abc123def456`).
2. Start the **Ubuntu agent** with `--host-machine-id`:
```bash
python3 agent.py \
  --url http://192.168.56.1:8000 \
  --enrollment-key "<AGENT_ENROLLMENT_KEY>" \
  --host-machine-id "m-abc123def456" \
  --interval 5
```
The dashboard will now display the notice: *"Virtual guest: shares the physical resources of its host, so it is not an independent server."* and the Correlation Agent will recognize host-VM resource contention.

---

## Option B: Bridged Adapter (Trusted Private LAN Only)
If your Windows host and VM are on a trusted home/lab router:
1. VM **Settings** -> **Network** -> **Adapter 1** -> **Attached to: Bridged Adapter**.
2. Find your Windows LAN IP (`ipconfig`, e.g., `192.168.1.42`).
3. Set `API_HOST=192.168.1.42` in `.env`, add a firewall rule scoped to `192.168.1.0/24`, and run the Ubuntu agent with `--url http://192.168.1.42:8000`.
4. Avoid Bridged mode on public/university Wi-Fi networks.
