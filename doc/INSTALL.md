# Installation Guide

## Overview

nimRum runs on Raspberry Pi devices over WiFi. You need at minimum:
- **1 TX device** — transmitter + web interface (wired Ethernet recommended, or acting as AP itself)
- **1+ RX devices** — speakers (WiFi, 5GHz recommended)
- **1 SRC device** — audio source (can run on same Pi as TX)

Each device runs a nimRum service managed by systemd.

## Hardware Requirements

- Raspberry Pi 3B, 4B, or Zero 2W
- I2S DAC sound card (HiFiBerry, IQaudio, JustBoom, or similar)
- WiFi: 5GHz. We strongly recommend a USB adapter with the **MediaTek MT7612U**
  chipset, for example
  [this dual-band adapter](https://thepihut.com/products/dual-band-usb-wifi-adapter-for-raspberry-pi-5ghz-2-4ghz-mt7612u)
  (in-kernel driver, nothing to install). With it plugged in, add
  `dtoverlay=disable-wifi` to `/boot/firmware/config.txt` so the receiver uses the
  adapter and not the built-in WiFi. Built-in WiFi also works.
- SD card (8GB sufficient)

## Raspberry Pi OS Setup

Start with **Raspberry Pi OS Lite (64-bit, Trixie)** or Bullseye.

### Essential configuration

1. Enable SSH
2. Set a unique hostname for each device
3. Connect to your WiFi network (5GHz band)
4. Disable NTP (required for sync accuracy):
   ```bash
   sudo systemctl disable systemd-timesyncd.service
   sudo systemctl stop systemd-timesyncd.service
   ```
5. Stop the WiFi background roam scan (required on WiFi — see below):
   ```bash
   sudo install -m 0755 -o root -g root \
       device-config/networkmanager/90-nimrum-no-bgscan \
       /etc/NetworkManager/dispatcher.d/
   ```
6. Disable WiFi power save (required on WiFi — see below):
   ```bash
   # NetworkManager hosts:
   sudo install -m 0644 -o root -g root \
       device-config/networkmanager/90-nimrum-no-powersave.conf \
       /etc/NetworkManager/conf.d/
   sudo systemctl restart NetworkManager

   # Hosts without NetworkManager (dhcpcd/wpa_supplicant, systemd-networkd):
   sudo install -m 0644 -o root -g root \
       device-config/systemd/nimrum-wifi-powersave.service \
       /etc/systemd/system/
   sudo systemctl enable --now nimrum-wifi-powersave
   ```
7. Configure your I2S DAC overlay in `/boot/firmware/config.txt`

`scripts/setup-device.sh` does steps 2, 4, 5, 6 and 7 for you.

### The WiFi background scan, and why it has to go

If your receivers use WiFi, this is the single setting most likely to cost you
sync, and it is on by default.

NetworkManager hands wpa_supplicant a background-scan policy of
`simple:30:-65:300` — scan every 30 s while the signal is below −65 dBm,
otherwise every 300 s. Its purpose is to keep a list of roaming candidates warm
so a client can switch access points instantly. It is unconditional: it never
asks whether a roam is needed, and the signal only chooses which interval
applies.

That is the right behaviour for a laptop. On a receiver bolted to a wall it is
harmful, because a scan takes the radio off-channel. Clock synchronisation
needs a steady run of packet arrivals, so it must re-converge after every scan
— and re-converging takes longer than the interruption did. The result is a
sawtooth: sync recovers, the next scan fires, sync drops again.

The lower branch is the real trap. A receiver sitting near −65 dBm scans every
30 s, which is shorter than the recovery, so it **never locks at all**. That
looks exactly like a hardware or driver limitation of the device, and is easy
to accept as one.

**Only receivers managed by NetworkManager are affected**, because NetworkManager
is what injects the policy. A receiver using systemd-networkd, dhcpcd or
wpa_supplicant directly has no background-scan policy set at all and needs
nothing done — `wpa_cli get_network <id> bgscan` simply fails on those. A mixed
fleet can therefore show this plainly on some devices and not at all on others,
which makes it easy to misattribute to the wireless adapter or the board rather
than to the network stack.

There is no NetworkManager setting for this: it is not in `NetworkManager.conf`,
NetworkManager builds the policy in code, and the supplicant's own config file
is not consulted because NetworkManager supplies the network block over D-Bus.
Pinning `802-11-wireless.bssid` does suppress it, but a pinned BSSID refuses
every other access point even after the link drops — so a replaced access point
leaves a receiver that cannot associate, and because it lives in the profile it
survives the reboot you would try in order to recover. The dispatcher script
clears the policy at runtime on every connect instead: the receiver associates
freely each time and then stops looking, with nothing stored that can go stale.

Verify it on a connected receiver — the second command should print nothing:

```bash
wpa_cli -i wlan0 list_networks          # note the id marked [CURRENT]
wpa_cli -i wlan0 get_network <id> bgscan
journalctl -t nimrum-no-bgscan          # one line per connect
```

If you change your wireless network, reconnect or reboot the receivers and they
will pick an access point again from scratch.


### WiFi power save, and why it has to go too

Same class of problem as the background scan, and just as invisible: **on by
default**, costs nothing in packet loss or signal, and destroys arrival timing.

With power save enabled the receiver's radio sleeps between beacons. The access
point buffers frames for it and delivers them in a burst when it wakes. Every
indicator you would normally check stays clean — signal strength is fine, packet
loss is zero, retries are zero — while the inter-arrival time of audio packets
becomes wildly uneven. Arrival timing is the only property a receiver holding a
jitter buffer actually depends on.

Measured on one receiver that had it enabled while an identical unit on the same
access point and channel did not:

| | min | avg | max |
|---|---|---|---|
| power save **on** | 2.6 ms | **64.9 ms** | 165.3 ms |
| power save **off** | 1.5 ms | 5.7 ms | 30.9 ms |
| the identical unit, off | 0.9 ms | 1.9 ms | 3.8 ms |

What that did downstream: the receiver repeatedly ran out of audio and had to
correct its timing, about 200 times a minute. None of it reported as a network
fault anywhere.

**It does not persist by itself.** `iw dev <iface> set power_save off` survives
re-association but not an interface down/up or a reboot, so a device configured
by hand reverts the next time it restarts — and a fleet whose setting is correct
only because nothing has rebooted is not configured, it is lucky. Use the
NetworkManager drop-in or the systemd unit from step 6 rather than the command.

Verify with:
```bash
iw dev wlan0 get power_save      # must print: Power save: off
```

A useful cross-check that costs nothing: ping your transmitter from each receiver
for a few seconds. On a healthy 5 GHz link every receiver should sit at a couple
of milliseconds average with a single-digit maximum. A receiver whose average is
tens of milliseconds while reporting no loss is almost always this.

## Install nimRum

### System packages (all devices)

```bash
sudo apt update
sudo apt install -y python3-pip alsa-utils libasound2-dev libsndfile1-dev \
    libavcodec-dev libavformat-dev libavutil-dev
```

`alsa-utils` provides `amixer`, which the receiver uses to set up its sound card.
The FFmpeg libraries are used only by the audio source, and it needs the versions in
Raspberry Pi OS Trixie.

### Install from PyPI

```bash
sudo pip3 install --break-system-packages nimRum
sudo ldconfig
```

### Or install a wheel file

Copy the appropriate wheel to the device and install:

```bash
sudo pip3 install --break-system-packages nimrum-*.whl
sudo ldconfig
```

For upgrades:
```bash
sudo pip3 install --break-system-packages --force-reinstall --no-deps nimrum-*.whl
sudo ldconfig
```

Or deploy from your dev machine (after building):
```bash
export NIMRUM_TX_HOST=<your-tx-hostname>
./scripts/deploy.py -d "<device-number>" -b --with-deps
```

## Configuration

### RX device (speaker)

Create `/root/nimRum/rxConfig.yaml`:
```yaml
nimRumRXConfig:
  pcmDevName: "default"   # ALSA playback device (aplay -l to list)
  pcmMode: auto           # auto | mmap | writei (see below)
  printLevel: note        # err | warn | note | debug
  ssh_user: pi            # login user TX uses to deploy to this device
                          # (see "Fleet SSH setup" below)
```

`pcmMode` selects the ALSA access method. `auto` picks mmap on ALSA < 1.2.10 and
the rw path (`snd_pcm_writei`) on newer ALSA, which is right for most boards.
Both are non-blocking; they differ in the write call and how readiness is waited
for. Some DACs only work with one of them: if you get constant XRUNs, or a device
that claims to be locked but drifts, force the other one (`mmap` or `writei`).
The startup line `HalPlay: pcmMode ... -> ALSA access ...` shows what is
actually in use.

On first run, `runNimRumRx` saves a `rxConfig.last` with all available
settings — rename to `rxConfig.yaml` to customize.

### TX device (transmitter)

On first start without a configuration, TX writes a template to
`~/nimRum/txConfig.yaml` (`/root/nimRum/` for the service) and runs on it. The Web
UI's **Config** tab is the easiest way to edit it, and it also edits the RX and SRC
configuration files of every device from the same page. Or create
`/root/nimRum/txConfig.yaml` yourself:
```yaml
nimRumTXConfig:
  mainVolume: 20
  latency_us: 100000
  default_layout: stereo

  channelLayouts:
    stereo:
      channels: {0: FL, 1: FR}

  clients:
    - name: <rx-hostname>
      location: living-room
      layouts:
        stereo: {channel: 0, level: 0}
```

Add one entry per RX speaker under `clients`. The `name` must match the
RX device's hostname.

### SRC device (audio source)

Create `/root/nimRum/audioSourceConfig.yaml`:
```yaml
sourceName: "My Source"
captureMode: spdif
targetHost: ""            # empty = auto-discover TX
```

Use `captureMode: file` and `filePath: /path/to/music.flac` for file playback, or
start it with `runNimRumAudioSource --file /path/to/music.wav`. Files are read with
libsndfile (WAV, FLAC, OGG and more) and loop forever. All settings:
`nimRum/audio_source/audioSourceConfig.md`.

## Fleet SSH setup

The TX Web UI can deploy a new wheel and restart or reboot RX/SRC devices for
you ("Fleet update"). To do that, TX opens an SSH connection to each device and
runs `pip` and `systemctl` under `sudo`. This needs three things on **every**
RX/SRC device:

1. **A non-root login user** — typically `pi` on Raspberry Pi OS, or a user you
   create such as `nimrum`. It must have passwordless `sudo`:
   ```bash
   # on the RX/SRC device, as an admin user
   sudo usermod -aG sudo <user>
   echo '<user> ALL=(ALL) NOPASSWD:ALL' | sudo tee /etc/sudoers.d/<user>
   sudo chmod 440 /etc/sudoers.d/<user>
   ```

2. **The TX's SSH public key installed for that user.** Generate a key on TX
   once (if you do not already have one), then copy it to each device:
   ```bash
   # on the TX device, once
   ssh-keygen -t ed25519 -f ~/.ssh/id_nimrum -N ""

   # for each RX/SRC device
   ssh-copy-id -i ~/.ssh/id_nimrum.pub <user>@<device-hostname-or-ip>
   ```
   Point the Web UI at this private key (it is configured at TX startup; see the
   TX service/config). Verify it works with no password prompt:
   ```bash
   ssh -i ~/.ssh/id_nimrum <user>@<device> 'sudo -n true && echo OK'
   ```

3. **`ssh_user` set in that device's `rxConfig.yaml`** (or `audioSourceConfig.yaml`
   for a SRC) to the user from step 1. The device reports this to TX in its
   discovery ping, and TX remembers it — so this file is the single place you set
   it. If you leave it empty, TX assumes `pi`.

Notes:
- **Do not use `root`.** It works, but the deploy only needs a normal user with
  `sudo`, and running fleet operations as root is unnecessary risk.
- If a fleet update reports an authentication failure for a device, it almost
  always means step 2 or 3 is missing or the user in `ssh_user` cannot log in
  with TX's key.
- The RX/SRC **service** still runs as configured (often root) — this user is
  only for TX-initiated SSH management, not for running the audio process.

## Start Services

### Install systemd services (from dev machine)

```bash
./scripts/install-systemd.sh <hostname> rx      # RX device
./scripts/install-systemd.sh <hostname> tx      # TX + WebUI
./scripts/install-systemd.sh <hostname> src     # Audio source
```

### Manual start (for testing)

```bash
runNimRumRx              # On RX device
runNimRumTx              # On TX device
runNimRumWebUI           # On TX device (port 80)
runNimRumAudioSource     # On SRC device
```

## Access the Web UI

If avahi/mDNS is installed on the TX device:
```
http://<tx-hostname>.local
```

Or use the TX device's IP address directly:
```
http://<tx-ip-address>
```

The WebUI provides: topology view, volume control, channel mapping,
EQ calibration, fleet management, and configuration editing.

## Building from Source

### Prerequisites

- Docker (for cross-compilation of C libraries)
- Python 3.9+, `python3-build` package

### Build

```bash
cd nimRumPkg

# Build Docker images (one-time, pulls base images from ghcr.io automatically)
./clibs/docker/rebuildDocker.sh

# Build everything (C libs + Python wheels)
./build.sh
```

Output: `dist/nimrum-*-linux_aarch64.whl` and `dist/nimrum-*-linux_armv7l.whl`

### Deploy to fleet

```bash
export NIMRUM_TX_HOST=<your-tx-hostname>
./build.sh -d "4 8 9" -b    # Build + deploy to specific devices + restart
./build.sh -b                # Build + deploy to all + restart
```

## Important Notes

- All devices must run the **same nimRum version** (wire protocol is versioned)
- NTP must be **disabled** on all devices — nimRum handles its own clock sync
- Use **5GHz WiFi** — 2.4GHz has too much interference for tight sync
- **Install `90-nimrum-no-bgscan`** on every WiFi receiver managed by NetworkManager.
  Its default background roam scan takes the radio off-channel on a timer and the
  sync filter cannot stay converged through it. A receiver near the −65 dBm
  threshold scans so often that it never locks at all. Receivers on
  systemd-networkd, dhcpcd or bare wpa_supplicant are unaffected. See "The WiFi
  background scan" above.
- Prefer a **non-DFS 5GHz channel**. On a DFS channel the access point must vacate
  within seconds if it detects radar, moving every client at once — which shows up
  as all speakers losing sync simultaneously. Note non-DFS channels may permit
  lower transmit power in your region, so expect to trade a few dB of margin.
- Optional: see `MEAS_MACHINE.md` for setting up a device that measures what the
  speakers actually do acoustically, rather than what they report.

Problems or suggestions: [GitHub issues](https://github.com/abtaudio/nimRumPkg/issues),
or mail evaluate@abtaudio.tech.
