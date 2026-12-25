# 🍿 Ultimate Home Media Server

![Docker](https://img.shields.io/badge/docker-%230db7ed.svg?style=for-the-badge&logo=docker&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black)
![Raspberry Pi](https://img.shields.io/badge/-RaspberryPi-C51A4A?style=for-the-badge&logo=Raspberry-Pi)

Welcome to your fully automated, Dockerized home media server! This stack provides everything you need to request, download, manage, and stream your favorite movies and TV shows securely. It turns a Raspberry Pi 4 into a small **virtual NAS**: any number of USB drives are pooled into a single path (`/mnt/storage`) with [mergerfs](https://github.com/trapexit/mergerfs), used by every container and shared on the network over SMB.

> **Not on a Raspberry Pi?** [DEPLOY.md](DEPLOY.md) is the short path for a NAS or any machine that already runs Docker.

## 🧭 Where to Start

| You want to | Read |
| :--- | :--- |
| Install it on a Raspberry Pi with USB drives | [Installation & Deployment](#%EF%B8%8F-installation--deployment), then [Keep the Pi Up](#-keep-the-pi-up) |
| Install it on a NAS or a PC that already runs Docker | [DEPLOY.md](DEPLOY.md) |
| Use it day to day | [Accessing Your Apps](#-accessing-your-apps) |
| Update a running install | [Updating the Pi](#-updating-the-pi) |
| Run your own project next to it | [Add Your Own Apps](#-add-your-own-apps) |

Options, each one off until you turn it on:

| Option | What it does | Turn it on |
| :--- | :--- | :--- |
| [VPN](#%EF%B8%8F-vpn-optional) | Transmission, and only Transmission, goes through a VPN. | 4 lines in `.env` |
| [Watchdog](#watchdog) | Brings the apps back after a USB drive drop and alerts you on Discord. | `sudo ./watchdog/install.sh` |
| [Fake releases](#fake-releases) | Sonarr and Radarr turn down the "episodes" that are programs (`.exe`), and any that slips through is removed and searched again. | `sudo ./fakes/install.sh` |
| [Wifi fallback hotspot](#wifi-fallback-hotspot) | The Pi opens its own wifi when the home network is gone, so the films stay watchable. | `sudo ./hotspot/install.sh` |
| [One Piece scans](#%EF%B8%8F-one-piece-scans-optional) | A home page card and a Discord post for each new chapter. | 2 lines in `.env` |
| [Video games](#-video-games-optional) | Kirby: a catalogue per console (Switch, Nintendo, PlayStation, Xbox, Sega, retro, PC), searched and downloaded like films. | 2 lines in `.env` |
| [Portkey links](#-portkey-links-optional) | Portkey: a link that sends a film, a series, a manga, a game or one of the server's apps to anyone, until it expires. | 1 line in `.env` |
| [ZeroTier devices](#%EF%B8%8F-zerotier-devices-optional) | A home page card that lets new devices into the ZeroTier network and names them; the phone app names itself. | 3 lines in `.env` |
| [Resin printer](#%EF%B8%8F-resin-printer-optional) | A home page card that shows while the Anycubic printer is on, with the print going on. | 2 lines in `.env` |
| [No login at home](#-passwords) | Radarr, Sonarr and Prowlarr open without a password on the home network. | 1 line in `.env` |

Every setting goes in one `.env` file next to `docker-compose.yml`: copy [`.env.example`](.env.example), which lists them all.

---

## 🚀 The Stack

This environment is powered by the *Arr* suite and Jellyfin:

| Service | Description | Port |
| :--- | :--- | :--- |
| **Home page** | One page that links to every app below, served by [Caddy](https://caddyserver.com/). It shows how full the data disk is. | `80` |
| **[Jellyfin](https://jellyfin.org/)** | Open-source media streaming server. | `8096` |
| **[Sonarr](https://sonarr.tv/)** | Smart PVR for automatic TV Show downloading and sorting. | `8989` |
| **[Radarr](https://radarr.video/)** | Smart PVR for automatic Movie downloading and sorting. | `7878` |
| **[Transmission](https://transmissionbt.com/)**| Fast, easy, and free BitTorrent client. | `9091` |
| **[Bazarr](https://www.bazarr.media/)** | Fetches subtitles matched to each release and re-times them on the audio. | `6767` |
| **[Prowlarr](https://prowlarr.com/)** | Indexer manager/proxy built to integrate with Sonarr/Radarr. | `9696` |
| **[FlareSolverr](https://github.com/FlareSolverr/)**| Proxy server to bypass Cloudflare protection for indexers. | `8191`, inside Docker only |
| **[Gluetun](https://github.com/qdm12/gluetun)** | Optional VPN client that Transmission goes through (see VPN). | |
| **Ohara** | Optional manga library: finds volumes through Prowlarr, downloads and reads them (see Anime and Manga). | `8585` |
| **Kirby** | Optional video games, console by console: catalogues searched through Prowlarr, downloaded by Transmission, installed from the console (see Video Games). | `8587`, `8586` |
| **Portkey** | Optional links to a film, a series, a manga, a game or an app, from anywhere, until they expire (see Portkey Links). | `8589` |

---

## 📁 Storage Layout

Each USB drive is mounted on its own under `/mnt/disks/`, and mergerfs merges them all into one pool. Apps, Docker and the network share only ever use the pool.

```text
/mnt/
├── disks/               # Physical drives (never used directly)
│   ├── disk1/
│   ├── disk2/
│   └── ...
└── storage/             # The pool = every disk merged (the only path you use)
    ├── complete/        # Finished downloads
    ├── incomplete/      # Active downloads
    ├── movies/          # Sorted movies
    ├── shows/           # Sorted TV shows
    ├── anime/           # Sorted anime series
    ├── manga/           # Manga volumes, one folder per series (optional, see Ohara)
    └── games/           # Games, one folder per console then per game (optional, see Kirby)
```

Inside every container the pool is mounted at `/data` (`/data/movies`, `/data/shows`, `/data/anime`, `/data/complete`, `/data/incomplete`).

Good to know:

- **No RAID.** Files are stored whole on one of the drives. If a drive dies you only lose what was on that drive, and every drive stays readable on its own.
- **Adding a drive** = mount it under `/mnt/disks/diskN` and remount the pool. Nothing to change in Docker.
- **Prefer `ext4`** for every drive. `exFAT` works but has no permissions, no hardlinks and no journal.
- **Power:** a Pi 4 can only feed about 1.2 A across all its USB ports. With more than one drive, use a powered USB hub or self-powered enclosures, plugged into the blue USB 3 ports.
- **JMicron enclosures** (`lsusb` shows `152d:a578`, sold as SABRENT among others) misbehave in UAS mode on the Pi 4: under load they reset again and again until the USB controller dies (`xHCI host controller not responding, assume dead` in `dmesg`) and every drive drops. Turn UAS off for them by adding `usb-storage.quirks=152d:a578:u` at the end of the single line of `/boot/firmware/cmdline.txt` (it takes effect at the next boot; `echo 152d:a578:u | sudo tee /sys/module/usb_storage/parameters/quirks` applies it now, for drives plugged in afterwards).

---

## 🛠️ Installation & Deployment

### 1. Mount the Drives

Find your drives' UUIDs:
```bash
sudo blkid
```

Create the mount points and install mergerfs:
```bash
sudo apt install -y mergerfs
sudo mkdir -p /mnt/disks/disk1 /mnt/disks/disk2 /mnt/storage
```

Add one line per drive to `/etc/fstab`, then the pool line:

```text
# Physical drives (ext4)
UUID=YOUR-UUID-HERE /mnt/disks/disk1 ext4 defaults,noatime,nofail,x-systemd.device-timeout=10 0 2
# Physical drives (exfat - needs uid/gid for Docker write access)
UUID=YOUR-UUID-HERE /mnt/disks/disk2 exfat defaults,noatime,nofail,x-systemd.device-timeout=10,uid=1000,gid=1000,umask=002 0 0

# The pool
/mnt/disks/* /mnt/storage fuse.mergerfs allow_other,cache.files=partial,dropcacheonclose=true,category.create=mfs,moveonenospc=true,minfreespace=20G,fsname=storage,nofail,x-systemd.requires-mounts-for=/mnt/disks/disk1,x-systemd.requires-mounts-for=/mnt/disks/disk2 0 0
```

> **⚠️ CRITICAL:** keep `nofail` on every line. Without it, a missing or unpowered drive drops the Pi into emergency mode at boot and it never joins the network.

Apply the mounts and create the folders:
```bash
sudo systemctl daemon-reload
sudo mount -a
sudo mkdir -p /mnt/storage/{movies,shows,complete,incomplete}
sudo chown -R 1000:1000 /mnt/storage
```

Make Docker wait for the pool, so containers never write to the SD card when a drive is missing:
```bash
sudo mkdir -p /etc/systemd/system/docker.service.d
printf '[Unit]\nRequiresMountsFor=/mnt/storage\n' | sudo tee /etc/systemd/system/docker.service.d/wait-for-storage.conf
sudo systemctl daemon-reload
```

The flip side: when a drive drops off the USB bus, even for a second, systemd unmounts it and stops Docker with every app, and nothing starts them again once the drive is back. Install the [watchdog](#watchdog), which brings everything back within a minute and tells you on Discord:
```bash
sudo ./watchdog/install.sh
```

Optionally, move Docker's own data (images, containers, volumes: 15 GB and more) off the SD card, onto an `ext4` partition of a drive. It must be `ext4`, as Docker cannot keep its layers on exFAT, and it is mounted at `/mnt/docker`, outside `/mnt/disks` so it never joins the pool. On the Pi it is the last 64 GB of the NAS SSD (`sda3`). With Docker and containerd stopped:
```bash
sudo mkfs.ext4 -E nodiscard -L docker /dev/sdX3
sudo mkdir -p /mnt/docker
echo 'UUID=YOUR-UUID-HERE /mnt/docker ext4 defaults,noatime,nofail,x-systemd.device-timeout=10 0 2' | sudo tee -a /etc/fstab
sudo systemctl daemon-reload && sudo systemctl start mnt-docker.mount
sudo rsync -aHAXS --numeric-ids /var/lib/containerd/ /mnt/docker/containerd/
sudo rsync -aHAXS --numeric-ids /var/lib/docker/ /mnt/docker/docker/
```
Then point containerd at it (`root = "/mnt/docker/containerd"` in `/etc/containerd/config.toml`) and Docker too (`"data-root": "/mnt/docker/docker"` in `/etc/docker/daemon.json`), and make both wait for the drive:
```bash
sudo mkdir -p /etc/systemd/system/containerd.service.d
printf '[Unit]\nRequiresMountsFor=/mnt/docker\n' | sudo tee /etc/systemd/system/containerd.service.d/wait-for-docker-disk.conf
printf '[Unit]\nRequiresMountsFor=/mnt/storage /mnt/docker\n' | sudo tee /etc/systemd/system/docker.service.d/wait-for-storage.conf
sudo systemctl daemon-reload && sudo systemctl start docker
```
The watchdog finds `/mnt/docker` in fstab and remounts it like the other drives before it starts Docker. `mkfs` without `-E nodiscard` sends a TRIM over USB, which some USB controllers do not survive.

Cap the container logs, so an app that loops on an error can never fill the SD card (30 MB per container at most):
```bash
printf '{\n  "log-driver": "json-file",\n  "log-opts": { "max-size": "10m", "max-file": "3" }\n}\n' | sudo tee /etc/docker/daemon.json
sudo systemctl restart docker
```

Containers that already exist keep their old log settings: after this, run `docker compose up -d --force-recreate` once in each project folder.

### 2. Share the Pool on the Network (SMB)

```bash
sudo apt install -y samba
sudo smbpasswd -a $USER
```

Append to `/etc/samba/smb.conf`:
```ini
[storage]
   path = /mnt/storage
   read only = no
   valid users = YOUR-USER
   force user = YOUR-USER
   create mask = 0664
   directory mask = 0775
```

And in its `[global]` section:
```ini
   server min protocol = SMB3
   use sendfile = yes
   aio read size = 1
   aio write size = 1
```

```bash
sudo systemctl restart smbd
```

The NAS is then reachable at `smb://<YOUR-SERVER-IP>/storage`.

### 3. Network Tuning

Plug the Pi in with an **Ethernet cable** (gigabit) and check the negotiated speed, it must say `1000Mb/s`:
```bash
ethtool eth0 | grep Speed
```

Enable BBR and larger TCP buffers:
```bash
echo tcp_bbr | sudo tee /etc/modules-load.d/bbr.conf
sudo tee /etc/sysctl.d/99-nas-network.conf <<'CONF'
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
net.ipv4.tcp_rmem = 4096 131072 16777216
net.ipv4.tcp_wmem = 4096 65536 16777216
CONF
sudo modprobe tcp_bbr && sudo sysctl --system
```

Finally, give the Pi a fixed address with a DHCP reservation on your router.

### 4. Deploy the Server

```bash
git clone <this-repo> mediaserver && cd mediaserver
docker compose up -d
```

To run the stack on another machine (a NAS, a PC), override the defaults with a `.env` file next to `docker-compose.yml`. Copy `.env.example` to start from; [DEPLOY.md](DEPLOY.md) walks through the whole install:

```text
# Folder that holds movies/, shows/, complete/ and incomplete/
DATA_ROOT=/volume1/media
# User and group that own that folder (run `id` on the machine)
PUID=1026
PGID=100
TZ=Europe/Paris
# No login for Radarr, Sonarr and Prowlarr on the home network (see Passwords)
SKIP_LOCAL_LOGIN=1
# Port of the home page, if 80 is already taken (a NAS often uses it)
HOME_PORT=8088
```

Every line is optional. Without a `.env` the stack uses the Pi defaults: `/mnt/storage`, `1000:1000`, `Europe/Paris` and a home page at `http://dpi.lan`.

### 5. Point the Apps at `/data`

| App | Setting | Value |
| :--- | :--- | :--- |
| Transmission | Download / incomplete directory | `/data/complete`, `/data/incomplete` |
| Radarr | Root folder | `/data/movies` |
| Sonarr | Root folders | `/data/shows`, `/data/anime` |
| Jellyfin | Libraries | `/data/movies`, `/data/shows`, `/data/anime` (type *Shows*) |

---

## 🌐 Accessing Your Apps

Once Docker confirms all containers are `Started`, open your web browser and go to the home page:
`http://dpi.lan`

It is the only address to remember: it links to every app. Each app opens in its own tab, so the home page is always one tab away. It comes in three looks, *Reactor*, *Cyberpunk* and *Hogwarts*; the switch at the top right changes it and each device remembers its own choice.

Your own projects served on the same machine can take the same look and follow the switch: see [Add Your Own Apps](#-add-your-own-apps).

The search bar sends what you type straight to the right app: **Watch** looks for it in your Jellyfin library, **+ Movie** opens Radarr and **+ TV show** opens Sonarr with the search already running, ready to add.

**Online**, at the top right, opens the list of every container running on the machine (this stack and your own projects), its state and its ports as links: a new app shows up there by itself, without touching the page. A small `services` container reads it from Docker every 30 seconds (read-only socket, only the name, image, state and ports leave Docker). The counter next to *Online* turns to the warning colour when a container is stopped.

Under the apps, a bar shows how full the data disk is: a small `storage` container measures `DATA_ROOT` every minute and the page reads the result at `/disk.json`. The bar turns to the warning colour at 90 %.

The links follow the address you typed to reach the home page: open it by name, by IP or through a private network such as ZeroTier, and every link and search goes to that same address.

Each app is also reachable directly at `http://<YOUR-SERVER-IP>:<PORT>`. *Example:* To access Sonarr, type `http://192.168.1.50:8989`.

---

## 🛡️ VPN (optional)

The VPN option sends **Transmission, and only Transmission**, through a VPN. It adds one container, [Gluetun](https://github.com/qdm12/gluetun), that holds the VPN connection; Transmission borrows its network and has no other way out.

- **No leak:** when the VPN is down, Transmission is offline instead of downloading with your own address.
- **No script to babysit it:** Gluetun checks the connection and reconnects by itself. When a server keeps refusing the login, Gluetun would retry that same server forever, so a small watchdog ([autoheal](https://github.com/willfarrell/docker-autoheal)) restarts it, which makes it pick another server, and restarts Transmission so it re-attaches to the new tunnel.
- **Nothing else changes:** Jellyfin, the home page and the other apps keep their direct connection, and Radarr and Sonarr still reach Transmission under the same name.

Add these lines to your `.env`, then run `docker compose up -d`:

```text
COMPOSE_FILE=docker-compose.yml:docker-compose.vpn.yml
VPN_USER=your-service-username
VPN_PASSWORD=your-service-password
VPN_COUNTRY=Switzerland
```

`VPN_USER` and `VPN_PASSWORD` are the *service credentials* of your VPN account (NordVPN: *Set up NordVPN manually* in your account page), not the e-mail and password you log in with. `VPN_COUNTRY` is optional. The provider is NordVPN unless you set `VPN_PROVIDER` to another one [supported by Gluetun](https://github.com/qdm12/gluetun-wiki/tree/main/setup/providers). It needs Docker Compose 2.24 or newer.

Check that it works: the two addresses must be different.

```bash
curl -s https://ipinfo.io/ip                                # your own address
docker exec transmission curl -s https://ipinfo.io/ip       # the VPN's address
```

To be told about these restarts, add `AUTOHEAL_WEBHOOK_URL=` to `.env` with a webhook URL (for a Discord channel, append `/slack` to the webhook URL Discord gives you).

**Upload (ratio):** without a forwarded port, peers cannot connect to Transmission, so it downloads normally but uploads very little, which private trackers punish. NordVPN and Mullvad have none; ProtonVPN (paid plans) and PIA do. With one of those, add `VPN_PORT_FORWARDING=on`: Gluetun then only picks servers that forward, and a small `transmission-port` container sets Transmission's peer port to the forwarded one, again after each reconnection. ProtonVPN example, over WireGuard (lighter on the Pi):

```text
VPN_PROVIDER=protonvpn
VPN_TYPE=wireguard
VPN_WIREGUARD_KEY=the-PrivateKey-line
VPN_PORT_FORWARDING=on
```

The key comes from *Downloads → WireGuard configuration* in your Proton account, with *NAT-PMP (Port Forwarding)* ticked. Over OpenVPN instead, use the OpenVPN user name with `+pmp` added to its end. `docker exec transmission transmission-remote -pt` then answers `Port is open: Yes`.

**One seeding rule, Transmission's:** every torrent seeds until its ratio reaches Transmission's own limit, whatever app asked for it; Radarr, Sonarr and Ohara wait for Transmission to stop it before they remove it. So no app sets a ratio of its own: leave *Seed Ratio* empty on the indexers in Prowlarr. Set the limit once (0.85 here, above YggReborn's 0.75):

```bash
docker exec transmission transmission-remote -sr 0.85
```

Good to know: as long as the VPN lines are wrong or empty, Transmission does not start at all: read `docker compose logs --tail 30 gluetun` to see why.

How long a VPN drop lasts, with the default settings:

| Step | Delay |
| :--- | :--- |
| Gluetun reports itself unhealthy | about 15 s (checks every 5 s, 3 failures) |
| autoheal notices and restarts it | up to 30 s (`AUTOHEAL_INTERVAL`), 2 min after Docker started (`AUTOHEAL_START_PERIOD`) |
| Gluetun is connected to another server | 5 to 25 s |
| Transmission is back on the new tunnel | 3 to 4 min more (its check runs every minute, 3 failures, then autoheal) |

---

## 🩺 Keep the Pi Up

Small services run on the Pi itself, outside Docker, for the failures that Docker cannot fix: a USB drive that drops off, a fake download, and a home network that goes away. All are optional, each installs with one command and all report on the same Discord channel.

### Watchdog

A Raspberry Pi with USB drives has one weak spot: a drive that drops off the bus for a second (a cable touched, a power dip) gets unmounted, and Docker stops with it (it waits for the pool, see [Mount the Drives](#1-mount-the-drives)). The drive comes back, the apps do not, and nobody notices. The watchdog is a systemd timer that runs [`watchdog/watchdog.py`](watchdog/watchdog.py) on the host every minute.

**It repairs**, in this order: a drive that is plugged in again but not mounted, the pool, then Docker. Docker starts every app again by itself. A drive that came back under a new device name while its old mount stayed behind (the drive looks mounted but every read fails with *Input/output error*) has that mount and the pool detached first, then everything is mounted again. A udev rule runs the watchdog as soon as a USB drive is plugged in, so a USB drop is over in seconds, a minute at most.

**It checks**, and posts to Discord when a problem lasts:

| Problem | Reported after |
| :--- | :--- |
| A drive is missing or will not mount | 2 min |
| The pool is not mounted, or Docker is stopped | 2 min |
| A container of a Compose project is stopped | 2 min |
| The home page does not answer | 2 min |
| A container stays unhealthy (autoheal could not fix it) | 10 min |

While a problem lasts it reminds you every 6 hours, and it posts once more when everything is back. Every repair it makes is posted too, so you know a drive dropped even when nothing stayed broken. If Discord cannot be reached, the message goes out on a later run.

Install it, or update it after a `git pull` (it also installs the udev rule):

```bash
sudo ./watchdog/install.sh
```

Settings, in `.env`:

| Setting | What it does |
| :--- | :--- |
| `WATCHDOG_WEBHOOK_URL` | Discord webhook for the alerts. Without it, the watchdog uses `AUTOHEAL_WEBHOOK_URL` (with or without `/slack`). |
| `WATCHDOG_PING_URL` | Optional. A Pi that is off or offline cannot post anything: create a free check on [healthchecks.io](https://healthchecks.io) (period 1 minute, grace 5 minutes, Discord integration) and put its ping URL here. The watchdog pings it while all is well, and healthchecks.io warns you when the pings stop. |
| `HOME_PORT` | Port of the home page it checks (80). |

See what it did: `journalctl -u mediaserver-watchdog -n 20`. Run it now: `sudo systemctl start mediaserver-watchdog`. Stop it: `sudo systemctl disable --now mediaserver-watchdog.timer`.

> Stopping a container on purpose (`docker compose stop transmission`) also gets reported, once. Use `docker compose down` on a project you no longer run, so its containers are removed.

### Quiet While Someone Plays

`quiet` (in `docker-compose.yml`) lets the home network breathe while it is in use: every 20 s it looks for a PlayStation that is on (found by the same discovery Remote Play and chiaki-ng use), for a video Jellyfin is playing and, given `LIVEBOX_PASSWORD` (the box's admin password, by default the first 8 characters of its original wifi key), for the other devices' use of the Internet link: the Livebox's fibre counters minus the Pi's own, so Netflix on the TV or a video call counts whatever the device (3 Mb/s or more, `QUIET_OTHERS_MBPS`). Then Transmission goes into its turtle mode (the *alternative speed limits* set in Transmission, 2 MB/s down and 300 kB/s up here); five minutes after the last of them, full speed again, so the Pi downloads all it wants while nobody is home. It only lifts the turtle mode it turned on itself. The home page's turtle card shows whether downloads are slowed down and why, and picks the mode (port 8588, `/quiet` through Caddy): *On* or *Off* keeps the turtle mode so until *Auto* is picked again, which hands it back to quiet at once. `docker logs quiet` says when and why; it reads `JELLYFIN_API_KEY` from the `.env`, like the screen's feed.

### Wifi Fallback Hotspot

When the home network goes away (router reset, power cut, new wifi password), the Pi drops off it and nobody can reach it, even though it still runs fine. With this service, after **3 minutes** without a working home network (neither the Ethernet cable nor the wifi reaches the router) the Pi opens **its own wifi** with its wifi chip: join it from a phone, a TV or a laptop and the home page, Jellyfin and the films are there as usual. There is no internet on it, only the Pi.

- **Same address as at home.** The hotspot takes the address the Pi last had at home (on the cable when it is plugged in, else on the wifi), and its DNS answers `<hostname>.lan` (`dpi.lan`) with it, so bookmarks and the server saved in the Jellyfin apps keep working. The address is learned by itself and survives a reboot; set `HOTSPOT_ADDRESS` to force one.
- **It goes back by itself.** As soon as the cable reaches the router again, the hotspot closes. Every minute it also looks for the wifis the Pi knows, and as soon as one is back it closes the hotspot and joins it. The Pi 4's chip does not always see them in hotspot mode, so it also tries blindly every 20 minutes (the hotspot is off for about a minute each time).
- **It tells you.** Once back online it posts to Discord how long the hotspot lasted.

Add the password of the hotspot to `.env`, then install it (run again after a `git pull` that changed `hotspot/`):

```text
HOTSPOT_PASSWORD=at-least-8-characters
```
```bash
sudo ./hotspot/install.sh
```

| Setting | What it does |
| :--- | :--- |
| `HOTSPOT_PASSWORD` | Required. WPA2 password of the hotspot, 8 characters or more. |
| `HOTSPOT_SSID` | Name of the hotspot (`dpi-hotspot`). |
| `HOTSPOT_ADDRESS` | Optional. Fixed address for the hotspot, e.g. `192.168.1.229/24`. By default, the last address the Pi had at home. |
| `WATCHDOG_WEBHOOK_URL` | Discord webhook for the "back online" message, shared with the watchdog. |

Good to know:

- The hotspot is on **5 GHz** (channel 36): the current Pi 4 firmware sends nothing on 2.4 GHz in hotspot mode. Very old devices that only do 2.4 GHz will not see it.
- It needs NetworkManager (the default on Raspberry Pi OS since Bookworm). It works the same on a Pi on Ethernet or on wifi: the wifi chip is only needed for the hotspot itself.
- See what it did: `journalctl -u wifi-fallback -n 20`. Stop it: `sudo systemctl disable --now wifi-fallback`.

### Fake Releases

Popular episodes attract fakes: a torrent named like the episode that holds a program (`... H264-CAKES.exe`) instead of a video. Sonarr notices it after the download, warns *Found executable file* and leaves it in its queue, and nothing searches for a real one. [`fakes/fakes.py`](fakes/fakes.py) runs every 10 minutes and:

- **turns them down before the download**: a release profile in Sonarr and a custom format scored -10000 in every Radarr quality profile, both named *No programs (fakes)*, reject any release whose title ends with `.exe`, `.scr`, `.lnk`, `.msi`, `.bat`, `.cmd`, `.vbs`, `.ps1`, `.jar`, `.apk` or `.pif`. It sets them up by itself on its first run, and puts them back if they are deleted;
- **removes those that slip through**: a queued download with such a title, or in which Sonarr or Radarr found a program, is deleted from Transmission with its files, blocklisted, and searched again;
- posts what it removed to Discord (`FAKES_WEBHOOK_URL`, or the watchdog's webhook).

```bash
sudo ./fakes/install.sh
```

See what it did: `journalctl -u mediaserver-fakes -n 20`. Stop it: `sudo systemctl disable --now mediaserver-fakes.timer`.

---

## 🛡️ Garp: Watch Over the Pi (optional)

Garp keeps watch over the Pi and bans those who try ohara-gate's password. It lives in its own private repository, cloned here as `garp/` (ignored by this one); its README says how to switch it on.

---

## 🔄 Updating the Pi

Run these from the `mediaserver` folder on the Pi.

| To | Command |
| :--- | :--- |
| Get the latest version of this project | `git pull && docker compose pull && docker compose up -d` (the home page and the small services are images published on ghcr.io by `.github/workflows/images.yml`) |
| ... and the home page changed | nothing more: reload the page |
| ... and `watchdog/` or `hotspot/` changed | `sudo ./watchdog/install.sh` or `sudo ./hotspot/install.sh` |
| ... and Garp changed | `git -C garp pull`, then `docker compose up -d --build garp crowdsec` (and `sudo ./garp/install.sh` if its Lynis files changed) |
| Update the apps themselves | `docker compose pull && docker compose up -d` |
| Apply a change made in `.env` | `docker compose up -d` (and the `install.sh` of the watchdog or hotspot if it is their setting) |
| See what an app says | `docker compose logs --tail 50 radarr` |

Keep the Pi's checkout clean: change files on your computer, push, then `git pull` on the Pi. A file edited or copied by hand on the Pi makes the next `git pull` refuse to run.

**Backup:** every setting, account and database of the apps is in the `config/` folder, and your settings in `.env`. Copy both somewhere safe from time to time.

---

## 🧩 Add Your Own Apps

The Pi has room for your own projects next to the media stack: a dashboard, a bot, a tracker. Each one runs in its own container, can wear the hub's look and can get a live card on the home page.

### 1. Run it in its own Compose project

Keep your project in its own folder with its own `docker-compose.yml`, so it is started, updated and stopped without touching the media stack:

```yaml
services:
  my-app:
    build: .                     # or image: <your image>
    container_name: my-app
    ports:
      - 8080:8080                # a free port, see below
    volumes:
      - ./data:/app/data         # or /mnt/storage/... for bulky files
    restart: unless-stopped
```

```bash
docker compose up -d
```

Ports already taken by the stack: 80 (home page), 8096, 7878, 8989, 6767, 9696, 9091, 51413, 8585 (with Ohara), 8586 and 8587 (with Kirby), 8589 (with Portkey). `restart: unless-stopped` brings the app back after a reboot or after the [watchdog](#watchdog) restarts Docker, and the watchdog reports it on Discord if it stays stopped, like any container of a Compose project.

### 2. Give it the hub's look

Your pages can take the *Reactor*, *Cyberpunk* or *Hogwarts* look and follow the switch of the home page, without copying any style: load the theme kit the hub serves at `http://<host>/theme/`, put `class="t-app"` on `<body>` and use the `--t-*` colours and `.t-*` components. Everything is in [home/site/theme/README.md](home/site/theme/README.md).

### 3. Show a card on the home page

The home page can show a live summary of your app, which opens the app when clicked.

1. **Serve a status file.** Your app answers `GET /api/status.json` on its port, with the header `Access-Control-Allow-Origin: *` (the home page reads it from another port). The content is up to you: the figures you want on the card and an `updated_at` date.
2. **Add the card to all three looks**, [`reactor.html`](home/site/reactor.html), [`cyberpunk.html`](home/site/cyberpunk.html) and [`hogwarts.html`](home/site/hogwarts.html). Copy the card that points at port `8081` (`id="mandrake"`), give it your own `id`, title and port, and keep `hidden`: the card only shows once your app answers. In `reactor.html`, also give it a place in the three `grid-template-areas` lists (wide screen, tablet, phone): copy the `mand` line. In `hogwarts.html` the cards sit inside the Marauder's Map (`<div class="rooms">`), which has no named areas: just paste the card there; add its `id` to the `#trading-bot, .mandrake, .bifrost` rule if it should take the full width.
3. **Fill it with a script.** Copy [`mandrake.js`](home/site/mandrake.js): it fetches `http://<host>:8081/api/status.json`, writes the values into the card's `data-*` elements and removes `hidden`. When the app does not answer, it does nothing and the card stays hidden. Load your script at the bottom of the three pages, next to the other ones.
4. **Deploy:** `git pull` on the Pi. The site folder is mounted into the `home` container, so a reload of the page is enough.

The page already holds two such cards, on ports 8080 and 8081, for projects of the author. On a machine where nothing answers on those ports they stay hidden: replace them with yours or leave them.

## 🏴‍☠️ One Piece Scans (optional)

A small `kpiece` container watches [KPIECE](https://www.kpiece.fr/) for the new One Piece chapter (French scans). The home page then shows a card with the latest scan out (number, title, date), the next one with its announced date and a live countdown; the card opens the scan on KPIECE. When a new scan comes out, its link is posted to Discord.

It reads the same JSON files as the site itself, every 5 minutes and every minute around the announced release. The first run only remembers the current scan: Discord gets a message for the scans that come out after that, once each, even across restarts.

Add these lines to your `.env`, then run `docker compose up -d` (with the VPN option too, list the three files: `docker-compose.yml:docker-compose.vpn.yml:docker-compose.kpiece.yml`):

```text
COMPOSE_FILE=docker-compose.yml:docker-compose.kpiece.yml
KPIECE_WEBHOOK_URL=https://discord.com/api/webhooks/...
```

`KPIECE_WEBHOOK_URL` is optional: it is the webhook URL Discord gives you, as is (no `/slack` here). Without it the card still works. `docker compose logs kpiece` shows each scan it found.

## 📚 Anime and Manga

### Anime in VF or VOSTFR

Anime go through Sonarr like any series, in their own folder and with their own indexers and profile:

- **Indexers** (Prowlarr): [Nyaa.si](https://nyaa.si/) (with *Sonarr compatibility* on and *No remakes*) and Anime Tosho, next to YggReborn for the French releases. Prowlarr sends them to Sonarr's anime categories.
- **Root folder** `/data/anime`, and a Jellyfin library *Animes* (type *Shows*) on it.
- **Quality profile** *Anime VF / VOSTFR* (720p/1080p, minimum score 500), with these custom formats:

| Custom format | Release title | Score |
| :--- | :--- | ---: |
| MULTi | `MULTi`, but not `Multi-Subs` or `Multi-Audio` | 1500 |
| VOSTFR | `VOSTFR` | 1200 |
| Subs FR (tag) | `[FRE]` in the list of subtitles (Erai-raws) | 1100 |
| French (title) / French audio | `FRENCH`, `VF`… | 1000 |
| Multi-Subs | `Multi-Subs`, `Multiple Subtitle` (Crunchyroll subtitles, French included most of the time) | 600 |

A release with only English subtitles scores 0 and is never grabbed. When you add an anime, pick the series type *Anime*, the root folder `/data/anime` and this profile.

### Manga: Ohara (optional)

[Ohara](https://github.com/L00rdD/ohara) is a manga library made for this stack, on `http://<pi>:8585`, to read the volumes you own anywhere without wearing out the paper ones. It finds a series through Prowlarr (the *Books* category of YggReborn, Nyaa.si and Knaben, `OHARA_INDEXERS` to change them), gets all its volumes with Transmission (so through the VPN), files them in `manga/<Series>/`, keeps followed series complete and reads them in the browser. How it works is in its own README.

Here it reads Prowlarr's API key from `config/prowlarr/config.xml` and keeps its state in `manga/.ohara/`. The home page shows an *Ohara* card (*Flourish and Blotts* in Hogwarts): series, volumes, downloads under way and the volume being read.

Add the file to `COMPOSE_FILE` in your `.env`, then run `docker compose up -d --build`; Docker builds the image from Ohara's repository:

```text
COMPOSE_FILE=docker-compose.yml:docker-compose.ohara.yml
```

Update it with `docker compose build ohara && docker compose up -d ohara`.

#### Ohara from the internet, behind a password (optional)

`docker-compose.tunnel.yml` opens Ohara outside the home network without a domain nor a Cloudflare account: a Cloudflare quick tunnel gives an address on `trycloudflare.com`, which leads to `ohara-gate`, a Caddy that asks for a user and a password before letting through to Ohara. The address changes every day at `TUNNEL_HOUR` (8 by default), and each new one is said on the Discord channel linked in Ohara's settings; should the tunnel fall during the day, it comes back under a new address, said as well. The password never goes to Discord: whoever sees a link cannot get in without it.

Make the password's hash, then add the file after Ohara's in your `.env` and run `docker compose up -d --build` (single quotes around the hash: it is full of `$`):

```text
docker run --rm caddy:latest caddy hash-password -p '<password>'

COMPOSE_FILE=docker-compose.yml:docker-compose.ohara.yml:docker-compose.tunnel.yml
TUNNEL_USER=ohara
TUNNEL_HASH='<hash>'
```

`docker logs ohara-tunnel` shows the address of the day.

## 🔗 Portkey Links (optional)

Portkey makes a link that opens something of the server from anywhere, to send to a friend or to use on a phone away from home, with no account: a film, a whole series or one season, an anime, a manga, a game, or one of the apps themselves. Its page, `http://<pi>:8589`, answers on the home network only (and ZeroTier): pick a tab, search, pick how long the link lasts (an hour, 6 hours, 1 day, 2 days or a week) and click what to send; the link is created and copied. A series (or anything whose files sit in folders) asks first whether to send all of it or one season. The page also lists the links still alive, how many times each was downloaded or opened, and **Retirer** withdraws a link at once.

What the page offers follows the server. A tab shows for each folder that is there under `DATA_ROOT`: *Films* (`movies/`), *Séries* (`shows/`), *Animés* (`anime/`), *Mangas* (`manga/`), *Jeux* (`games/<console>/<game>/`). The *Apps* tab lists every container that runs, publishes a port and answers HTTP on it, read from the list the `services` container writes: Jellyfin, Ohara, Kirby, Transmission, and the other projects of the machine too. An app stopped or switched off is simply not there. `PORTKEY_HIDE` in `.env` names the containers never to offer (`portkey,home` by default).

A link to files opens a page of its own, the poster hanging in a turning ring of runes, with the title, summary, size and expiry. A film has one button that downloads the video (touching it pulls the poster into a whirl, as a Portkey does) and its subtitles below; a season, a series or a manga lists its files, folder by folder, each downloadable, and **Tout télécharger** takes them one after the other (the browser may ask to allow several downloads). Titles, summaries and posters come from Radarr and Sonarr; a manga's poster is the first page of its first volume; the rest keep their folder's name and an old boot for a poster. A download cut halfway resumes where it stopped.

A link to an app leaves a cookie in the browser that opens it, then the tunnel's address *is* the app, websockets included, until the link expires or is withdrawn; the next page loaded after that is a 404. Portkey gives the app the visitor's real address, so an app with a login still asks for it (Radarr and Sonarr too, even with `SKIP_LOCAL_LOGIN`); an app without one is open to whoever has the link. One app at a time per browser: opening a second app link replaces the first.

Everything goes through a Cloudflare quick tunnel (an address on `trycloudflare.com`, no account nor domain needed) to Portkey's public door, which is never published on the Pi and answers only `/d/<token>` and `/a/<token>` of the links still alive, and an app to the browser holding its cookie; anything else is a 404. A token is 32 random characters: it cannot be guessed, but whoever has the link has what it opens until it expires.

An **invitation** brings someone's iPhone the companion app, d-mediaserver-mobile, without the App Store nor TestFlight. In the *Invitation à l'app* tab, type whom it is for and send the link: on their iPhone, *Enregistrer mon iPhone* hands it a configuration profile that tells Portkey the iPhone's identifier (its UDID), and nothing stays installed. Their line then shows the iPhone; **Envoyer l'app** registers it in your Apple developer account and has GitHub build the app for it, about ten minutes, and their link then offers **Installer l'app**. This needs the app's repository with its App Store Connect key, and a GitHub token for Portkey in `.env` (`PORTKEY_GITHUB_TOKEN`, a fine-grained token on that repository, *Actions: read and write*); without the token, the build is put in `config/portkey/app` by hand.

The tunnel's address changes when it restarts (an update, a reboot of the Pi): a link already sent stops working then, and the page shows it again under the new address. Switch it on in `.env`:

```bash
COMPOSE_FILE=...:docker-compose.portkey.yml
```

## 🛰️ ZeroTier Devices (optional)

When the server is reached through a private [ZeroTier](https://www.zerotier.com) network, a **Devices** card on the home page lists the network's members: the ones waiting to be let in first, then the server, then the others by name, each with its address and when it was last seen. **Let in** authorizes a waiting device at once, **Rename** names one, **Remove** takes it off for good (never the server's own): it is hidden, and no longer comes back as waiting even when it keeps asking to join. It saves a trip to ZeroTier Central every time a new phone or laptop joins.

A phone running the companion app, d-mediaserver-mobile, needs no ZeroTier app nor VPN: the app is a ZeroTier node of its own around the home page. Once let in, it names itself on the card (*iPhone de David · app*), and on that phone the card has an **App settings** button. What the app and the server agree on (its user agent, the messages of its bridge, the routes below) is written in [`contracts/mobile.json`](contracts/mobile.json).

The card asks a small `devices` container, behind the home page at `/devices/` (no port of its own), which talks to ZeroTier Central's API with a token of the network's owner: on [my.zerotier.com](https://my.zerotier.com), *Account*, *API Access Tokens*. The token stays in `.env` on the server. Switch it on in `.env`:

```bash
COMPOSE_FILE=...:docker-compose.devices.yml
ZEROTIER_API_TOKEN=...
ZEROTIER_NETWORK=233ccaac27a3aff2   # your network's id
```

The server's own node is read from the host's ZeroTier identity (`/var/lib/zerotier-one/identity.public`). When ZeroTier does not run on the host itself, give it instead with `ZEROTIER_SELF=<node>` and `ZEROTIER_IDENTITY=/dev/null`.

Who may let in, rename and remove is up to you: list your own devices' nodes in `DEVICES_ADMINS` and only they get the buttons, the others see the card as a list and the service refuses their actions. A device is known by the ZeroTier address it asks from, so administer from the home page opened at the server's ZeroTier address; on the home network's address the card stays a list. The list goes by node, not by name, since the app names its phone itself. Without `DEVICES_ADMINS`, anyone who can open the home page can use the buttons.

```bash
DEVICES_ADMINS=a5d5c7f244,dc0bda24ec   # the nodes, comma separated
```

The same service sends **notifications** to the iPhones running the d-mediaserver-mobile app, through Apple's push service: to the admins, an iPhone that registered for the app and waits for it, then its app ready (Portkey), and the watchdog's alerts (the same message as on Discord, sent from the host so that it goes out with Docker down); to everyone, a new version of the app. The app asks once for the permission and gives its token to the service, kept in `config/devices/push.json` by node. It needs an APNs key of the Apple developer account that signs the app (*Certificates, IDs & Profiles*, *Keys*, *Apple Push Notifications service*), in `.env`:

```bash
APNS_KEY_P8_BASE64=...    # base64 -i AuthKey_XXXXXXXXXX.p8
APNS_KEY_ID=XXXXXXXXXX
APNS_TEAM_ID=...          # the developer team
```

Each phone also chooses what it follows: in the app, a bell 🔔 on the *One Piece* card (a new scan on KPIECE) and on the *Ohara* card (tomes that came in) turns that topic on or off for this phone (`NOTIFY_TOPICS`, kept in `config/devices/topics.json`). The kpiece watcher and Ohara (`OHARA_NOTIFY_URL`) tell the topic's followers through the service's internal door, `http://devices:8592/notify`.

Without it, nothing is sent. `docker exec devices python /app/push.py "Title" "Text"` notifies the admins by hand (`--all` for everyone, `--topic onepiece` for a topic's followers).

## 🎮 Video Games (optional)

[Kirby](https://github.com/L00rdD/kirby) does for games what Radarr does for films, on `http://<pi>:8587`, one section per console: Switch, NES to Wii U, Game Boy to 3DS, PlayStation 1 to 5, PSP and Vita, Xbox, Sega, Neo Geo, PC Engine and PC. Its catalogues need no key nor account: [titledb](https://github.com/blawar/titledb) for the Switch (French names, eShop icons), [libretro's box arts](https://github.com/libretro-thumbnails) for the older consoles up to the PS3, Wii U and first Xbox, Steam for the PC. The PS4, PS5, Vita, Xbox 360 and One have no open catalogue: they are searched directly on the indexers.

A game's page searches every Prowlarr indexer that has console games (or PC games), keeps the releases made for that console (never a PC build bundling an emulator; for cartridge consoles, also the small unlabelled ROMs), only those with French (said in the release, or known from the game's languages in titledb or Steam), and puts first the whole game, with sources, with the most seeders. Here RuTracker (see below) brings the best-seeded console releases. Transmission downloads them, through the VPN, into `games/<console>/<Game>/` (the folder names EmulationStation and ES-DE use: `switch`, `snes`, `ps2`, `pc`…), unpacks the scene RARs and the zipped discs, and seeds to its own ratio like everything else.

`games-share`, on port 8586, shows the `games/` folder read-only as a plain directory index. On a Switch with custom firmware, DBI, Tinfoil or Sphaira install from it over wifi (HTTP source `http://<pi IP>:8586/switch/`, the address Kirby shows above each console of its library); the same addresses download the files in a browser or an emulator front-end.

Here Kirby reads Prowlarr's API key from `config/prowlarr/config.xml` and keeps its state in `games/.kirby/`. The home page shows a *Kirby* card (*Exploding Snap* in Hogwarts): games, space used, downloads under way or else the latest games. Add the file to `COMPOSE_FILE` in your `.env`, with the share's address as the console reaches it (an IP), then run `docker compose up -d --build`:

```text
COMPOSE_FILE=docker-compose.yml:docker-compose.games.yml
KIRBY_SHARE_URL=http://192.168.1.229:8586
```

Kirby's repository is private for now: clone it on the machine and add `KIRBY_BUILD=/path/to/kirby` to the `.env`, so Docker builds from that copy. Update it with `docker compose build kirby && docker compose up -d kirby`.

**RuTracker** (optional, free account): the biggest console tracker, often 500 to 1000 seeders on the big games, with multi-language releases. In Prowlarr, add *RuTracker.org* with your login, the `flare` tag (Cloudflare checks its login page: FlareSolverr answers it) and a sync profile with RSS, automatic and interactive search off, so that Radarr and Sonarr never use it: Kirby asks Prowlarr directly.

## 🖨️ Resin Printer (optional)

A small `printer` container follows an Anycubic resin printer (made for the Photon Mono M7). While the printer is on, the home page shows a card with the print going on: the file, the progress and the layer, the time left and when it will be done, the resin used, and the slicer's picture of the part, dimmed where it is still to print. Next to it the printer turns in 3D, its build plate at the height of the layer being printed and the part coming out of the resin under it; drag it to turn it. The card opens a full view (`/printer.html`) to turn and zoom it. The card hides again when the printer is switched off.

The 3D printer is drawn to scale, but the part in it is the slicer's picture, not its real shape: the cloud does not give the sliced file of a print sent from Photon Workshop.

The M7 has no local API: on the home network it only answers a few ports that say it is there. So the container checks every 20 s that the printer answers on the network (every minute while it is off), and only while it does, reads the print from the Anycubic cloud, as the Anycubic web app does. Nothing is sent to the printer: it cannot start, pause or stop a print.

Add these lines to your `.env`, then run `docker compose up -d` (list every option file you use, e.g. `docker-compose.yml:docker-compose.vpn.yml:docker-compose.kpiece.yml:docker-compose.printer.yml`):

```text
COMPOSE_FILE=docker-compose.yml:docker-compose.printer.yml
ANYCUBIC_TOKEN=...
```

`ANYCUBIC_TOKEN` is the token of the Anycubic web app. To get it, sign in at [cloud-universe.anycubic.com](https://cloud-universe.anycubic.com/file), open the browser console (F12) and type `localStorage["XX-Token"]`, then copy the value without its quotes. It lasts about 90 days; when it has expired, the card says so: set the new one and run `docker compose up -d printer` again. Without a token the card only says that the printer is on.

`PRINTER_HOST` is the printer's name or IP on the home network, `M7.lan` by default. With several printers on the account, `PRINTER_NAME` picks the one whose name or model contains it (the first M7 by default). `docker compose logs printer` shows when the printer goes on and off, and any cloud error.

## 📺 Living-room Screen

The Pi's small HDMI screen shows what happens on the server and in the house, with [Errol](https://github.com/L00rdD/errol). It shows what plays on Jellyfin, a lamp that switches, the projection screen coming down, a download that finished, a film or an episode that entered the library, the next One Piece scan, Draupnir and, while the resin printer is on, its print (progress, layers, time left, preview). It also shows the weather, the next episodes to watch (Jellyfin's *Next up*), those airing today or tomorrow (Sonarr's calendar), the services that are down, and what happened since midnight (imports, downloads, videos started, lamps switched on, prints done, sessions that asked for an answer). When something happens, a print that starts, finishes or is cancelled included, it takes the screen for a minute; while a film plays, it shows a cinema marquee.

The `screen` service of the stack does the reading: [`screen/feed.py`](screen/feed.py) reads Jellyfin, Bifrost and Transmission every 3 s, Radarr, Sonarr and Jellyfin's next up every 30 s, the weather every 15 min, and the files of the other cards (`printer.json` too, when the optional `printer` service runs). It writes `screen.json`, which the home page serves at `/screen.json`. Errol itself is a separate project that runs on the Pi as a systemd service. It draws straight on the screen with the GPU, without a browser.

The cinema mode needs a Jellyfin API key (Jellyfin: *Dashboard → API Keys*), in `.env`:

```text
JELLYFIN_API_KEY=...
```

The weather comes from [Open-Meteo](https://open-meteo.com) (no account) for the house's place, in `.env` (decimal degrees); without it the screen shows no weather:

```text
WEATHER_LAT=<latitude>
WEATHER_LON=<longitude>
```

A torrent sent by Radarr or Sonarr is not news when it finishes, its import is: the feed knows them by their category in Transmission (`radarr`, `sonarr` or `tv-sonarr`, the apps' defaults). The day's counts are kept in `screen-today.json` (in the `disk-status` volume), so a restart does not lose them.

Then install Errol on the Pi:

```bash
git clone https://github.com/L00rdD/errol ~/errol
sh ~/errol/deploy/install.sh friday        # or cyberpunk
```

**Claude Code sessions (optional).** With [Cerebro](https://github.com/L00rdD/cerebro) running on a Mac, the screen and the home page show its Claude Code sessions as Cerebro draws them, each in its room of the X-Mansion with its X-Men, inside the card of the look, and on the screen a notice whenever a session waits for your answer. The home page draws them with Cerebro's own scene engine, built from its source into [`home/site/cerebro-scene.js`](home/site/cerebro-scene.js) by `sh home/cerebro/build.sh` (run it again when Cerebro's scenes change); its pictures come from the Mac through the home page (`/cerebro/`, never its API). In Cerebro's panel, turn on the network the Pi can reach (ZeroTier if the Pi has joined it, its address does not change; otherwise the local network) and copy its link, `http://<address>:4243/?key=<key>`. Put both halves in `.env`, then run `docker compose up -d`:

```text
CEREBRO_URL=http://10.147.17.5:4243
CEREBRO_KEY=...
```

While the Mac sleeps or is away, the feed has no `cerebro` and the card stays hidden; it asks the Mac again every 30 s. The card opens Cerebro's phone page: its link, key included, is in `screen.json`, so anyone on the home network can follow the sessions (the key only lets one read them).

`curl -s localhost/screen.json` shows what the screen gets. Its `errors` field lists the sources the feed could not read.

The home page has an **Errol** card in every look: it shows what the screen shows now, and switches its look (Friday, Cyberpunk, Hogwarts) within a few seconds. With *Follow this page's look* ticked, opening the home page in a look sets the screen to the same one. The settings are kept by the `screen` service (`/screen/settings`, in the `disk-status` volume).

## 🔑 Passwords

By default Radarr, Sonarr and Prowlarr each ask you to set up a login the first time you open them. If you would rather have no password to remember, add this line to your `.env` and run `docker compose up -d` again:

```text
SKIP_LOCAL_LOGIN=1
```

The three apps then open without a login from any device on your home network, even if a password was set before. To get the login back, delete the line (do not set it to `0` or `false`) and run `docker compose up -d`.

> **⚠️ CRITICAL:** with this option, never forward these ports to the internet on your router. Anyone who can reach them controls the apps.

Jellyfin is the only account to remember. If you lose its password, click **Forgot Password** on the Jellyfin login page from a device on your home network: Jellyfin writes a PIN to a file in its `config/jellyfin/` folder and tells you which one.

---
*Disclaimer: This repository and configuration are intended for managing personal, legally obtained media. Please respect the copyright laws of your country.*
