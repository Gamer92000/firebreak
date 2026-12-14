# Root an Echo Dot with Clock (5th Generation)

Use this guide for **Cheesecake, model `AEOCZ`**, on any of the six builds
firebreak lists: **8888, Fire OS 6575.1**, which it roots when no build is
named, and 6562, 8149, 8338, 8344 and 8349, each rooted as it stands, since
all six ship one firmware. firebreak puts rooted stock Fire OS in slot A and
headless TWRP in slot B, and keeps userdata. There is nothing to build:
firebreak downloads the few pieces it needs, each pinned by hash, and makes
the loaders and the rooted system image itself, on this computer. Run it from
a checkout of this repository, as `uv run firebreak`: the firebreak on PyPI
has no Cheesecake.

> [!IMPORTANT]
> **Nothing of this route has run on a Cheesecake.** No unit has been opened
> for it, soldered, flashed or asked for a byte. The route is Cannoli's, which
> has run on Echo Dots (5th Generation), over Cheesecake's own images, and
> what was assumed rather than read is listed under
> [What has run on a Cheesecake](#what-has-run-on-a-cheesecake). Treat a first
> run as a test: keep the soldered connection, and expect to run the command
> again rather than lose the Echo.
>
> Community supported. This Echo's route is kept by its author, Gamer92000,
> not by firebreak's maintainer, who has not tested it. It needs a soldered
> USB connection. Its rooted Fire OS takes adb from this computer's key alone,
> unless `--insecure-adb` opens it to any computer; its TWRP takes adb from
> any computer.

Cheesecake is the Echo Dot (5th Generation) with a clock display behind its
front panel: the same MT8519 SoC, the same NAND UBI volumes and the same
kinds of firmware, each an image of its own. It has no published amonet
unlock either, so it takes a route of its own, `unlock --device cheesecake`,
declared as a device plugin like the others. It is Cannoli's route whole:
[the Cannoli guide](cannoli.md) has it in full, this one says where
Cheesecake differs, and [the implementation notes](unlocking.md#cheesecake)
explain the boot chain and credit the research and software used.

## Connect USB

> [!WARNING]
> Nobody working on this route has opened a Cheesecake. Where its USB pads
> are is **assumed** to be where the Echo Dot (5th Generation) has them, on a
> board that carries a display as well. Do not solder by Cannoli's
> description alone: find the pads, and make sure which is ground, D− and D+
> before USB is connected to them. A pad that carries another voltage can
> damage the Echo or the computer.

On the Echo Dot (5th Generation) USB is exposed on the 3×3 matrix of gold
test pads in a recess behind the base's rubber foot: the matrix sits in a
white silkscreen box between the two large gold screw holes. Held as the
board is printed, `FLEX SIDE` at the top, GND is the centre pad of the nine,
D− the pad straight below GND, and D+ the corner pad to the left of D−.
[This visualization][visualization] shows the pads on a Dot, and [Echo Dot
Assist's guide][eda-pads] draws that board as printed. A Cheesecake may
carry the matrix elsewhere, or other pads beside it: nothing here has looked.

1. Disconnect power and USB.
2. Find the pads, and check the three against the USB connector's own ground
   and data lines with a meter before soldering to them.
3. Solder D+, D−, and ground to a USB cable or breakout. Leave the cable's
   5 V wire disconnected from these pads.
4. Insulate the connections and connect USB to the host. The Echo is powered
   from its own adapter; firebreak asks for that power to be cut and
   connected again each time it needs the Echo's bootloader.

The same three wires are the way back in if rooted Fire OS ever fails to
start: firebreak starts the Echo in its bootloader and puts TWRP back.

[visualization]: https://www.briandorey.com/post/echo-dot-5th-gen-smart-speaker-teardown#gallery-7
[eda-pads]: https://github.com/Gamer92000/echo-dot-assist/blob/main/devices/cannoli/README.md#1-open-the-dot-and-wire-usb

## Prepare the host

With the [prerequisites](../README.md#install) installed, one rule lets
firebreak reach the Echo's bootloader over USB. On Linux, from a checkout:

```sh
sudo groupadd -f plugdev
sudo install -m 644 contrib/73-cheesecake.rules \
  /etc/udev/rules.d/73-cheesecake.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Log out and back in if your account was added to either group. A user at
the machine needs neither: `TAG+="uaccess"` in `contrib/73-cheesecake.rules`
covers a local desktop session, and the groups matter over SSH or on a host
without systemd's `uaccess`. The rule is Cannoli's line for line, but for
the two ids that are this Echo's, each read from its own images: U-Boot's
fastboot, `1949:0670`, in the U-Boot payload, and the adb of rooted Fire OS,
`1949:0678`, which the system's `init.project.rc` sets, naming Cannoli's as
`0x066x` and Cheesecake's as `0x067x`. The bootloader is MediaTek's
`0e8d:2000`, as every Echo's here is.

On Windows, running `uv run firebreak` natively rather than in WSL is
reported to be what catches the bootloader's short USB window on a Cannoli:
pyserial sees it as a COM port at once, where a USB bridge in WSL does not
attach in time. Fastboot there needs Amazon's vendor ID in
`%USERPROFILE%\.android\adb_usb.ini` (`0x1949`) and Android's bootloader
driver.

TWRP does not come up as an Amazon or a MediaTek device: it is Google's
`18d1:d001`, named `Cheesecake-TWRP`. No Cheesecake has shown it;
[If TWRP does not answer](#if-twrp-does-not-answer) says what firebreak
reports in each case. Keep the Echo off Wi-Fi until it is rooted, so an
update cannot replace the supported firmware.

## What firebreak downloads

Every piece is fetched from a fixed URL and checked against its SHA-256 and
size before anything is written. None of it is Amazon's except the OTA.

| Piece | Where from | What it is |
| --- | --- | --- |
| The 8888 OTA | Amazon's own server, as for every device | the stock system, boot and U-Boot images; downloaded whatever build `stock` puts back, since TWRP and the loaders are made from it |
| Another build's OTA, where `stock` is given the build | the same | that build's own stock images |
| `twrp-cheesecake-<version>-<date>.zip` | [the recovery's release][recovery] | the TWRP ramdisk and its headless graphics library; firebreak packs the recovery image around Amazon's stock kernel |
| `cheesecake-adbd-<hash>.zip` | [the recovery tree's release][recovery] | the daemon that gives rooted Fire OS its root adb shell; built from AOSP |
| `ubivol.img` | the same release | the helper recovery uses to write and read back UBI volumes |
| `cheesecake-tools-<hash>.zip` | the same release | `magiskpolicy`, which patches the SELinux policy in recovery's memory: the one program of this route the Echo runs there |

All four come from Cheesecake's own release and none from Cannoli's or
Brownie's. The daemon, the policy tool and the UBI helper hold Cannoli's
programs byte for byte, in archives that name Cheesecake; the recovery is
built from Cannoli's tree over Cheesecake's own stock boot image, and has
not run anywhere. The pieces live in firebreak's cache, so a second run
downloads nothing. [The recovery tree][twrp-builder] builds the four
archives from pinned sources; a maintainer publishes them, and nobody who
roots an Echo needs that repository.

[recovery]: https://github.com/Gamer92000/twrp_device_amazon_cheesecake/releases
[twrp-builder]: https://github.com/Gamer92000/twrp_device_amazon_cheesecake

## Unlock and root

```sh
uv run firebreak unlock --device cheesecake
```

Nothing needs to be plugged in yet. firebreak downloads what it needs, asks
before the first write, `install TWRP in slot B, then replace slot A with
rooted Fire OS`, and asks about the rooted build too, since no Cheesecake has
run one. Each time it needs the Echo's bootloader it asks for the Echo's
power to be cut, starts listening on USB, and the power is connected again.
The bootloader answers on USB for under a second after power-on, so it only
works in that order.

Then, by itself:

1. Slot B gets TWRP and the bootloader that starts it, and the Echo restarts
   into it.
2. Slot A, slot B and the boot metadata are backed up to this computer, in
   `<data>/firebreak-backups/cheesecake-<serial>`, where `<data>` is
   `~/.local/share` on Linux. A later run of the same Echo reuses it.
3. firebreak reads the stock system image out of the OTA, on this computer,
   keeping every owner, mode and SELinux label, and rewrites the files that
   root it. The one file it does not make itself is the SELinux policy:
   recovery patches that with `magiskpolicy`, in its own memory, and hands
   it back. Then firebreak writes the image again, reads it back and
   compares it, pushes it to recovery, and has the Echo's own kernel mount
   it and read the changed files back. Nothing of this needs room on the
   Echo: a few seconds on the computer.
4. Slot A gets that image, the stock boot image and the rooted bootloader,
   each read back and compared, and the bootloader selects slot A. Then
   firebreak waits for the new system's adb, for up to 10 minutes: a first
   boot after a new image is slow.

> [!NOTE]
> A running TWRP drives nothing of the clock display: what it shows is the
> kernel's own doing, and no sign that TWRP failed or of a boot loop. TWRP
> is on USB as `18d1:d001`, `Cheesecake-TWRP`, and nothing is written while
> firebreak waits for it.

Before anything is flashed, the Echo's own loader tells firebreak how large
slot B's two volumes are, and the run stops where they are not what Cannoli's
Echoes report. Every write is read back and compared, and slot B is checked
unchanged before slot A is ever selected. `--force` skips the questions. With
another adb device plugged in too, name this Echo with `ANDROID_SERIAL`.

Once the install has finished, the bootloader in slot A boots slot B's
recovery while Volume Up is held from before the power goes on, as on a
Cannoli. Until then the button does nothing. The hook that reads it is
Cannoli's, and where it reads it is assumed to be the same on a Cheesecake.

Rooted Fire OS has a root adb shell over USB that takes this computer's adb
key alone: the image carries it as `/adb_keys`, so firebreak reads
`~/.android/adbkey` before anything is written, and starts adb once to make
one where there is none. `unlock --device cheesecake --insecure-adb` leaves
the root shell open to any computer, with no key. Either way its network
listener stays off. TWRP takes adb from any computer. If the first boot's adb
refuses this computer, the run stops and says to run the command again with
`--insecure-adb`. SELinux stays enforcing, with only the root `su` domain
permissive. The system starts no updater service and blocks Amazon's update
hosts.

## A port on top: layers

As on a Cannoli, a port for the Echo can go on in the same run, as a
**layer**:

```sh
uv run firebreak unlock --device cheesecake --overlay <the port's layer>.zip
```

[The Cannoli guide](cannoli.md#a-port-on-top-layers) has what a layer is and
how it is checked. For a Cheesecake two things differ:

- A layer may name any of the six builds, since every build is rooted where
  it stands: `unlock` puts that build on the Echo before it bakes the layer
  in, whatever the Echo held.
- A layer's manifest names a Fire OS build, not an Echo. One made for
  Cannoli on 8888 or 8349 names a build Cheesecake has too, and firebreak
  takes it; nothing in a layer says which Echo's bundle it was made from.
  So take one made for Cheesecake, from its own update bundle.

## Which build gets rooted

Echoes ship on, and Amazon updates them to, **8888**. `unlock --device
cheesecake` roots an Echo on 8888 on 8888, and one on any other listed build
on that build. In TWRP, firebreak tells which build slot A holds by hashing
its boot image against the builds the survey read. Then:

- **Any of the six**: rooted on that build, from an image made of that
  build's own OTA, and that build's stock boot image goes back on. No
  Cheesecake has run rooted 6562, 8149, 8338, 8344, 8349 or 8888, so each is
  asked about first, and `--force` answers for it.
- **A boot image left half-written**, as a run that stopped while it wrote
  `boot_a` leaves it, or an empty `boot_a`: rooted 8888 is written over it,
  or the build a layer names, and firebreak says so. That needs the backup
  the stopped unlock made on this computer; without it firebreak stops with
  nothing written, and [Restore stock](#restore-stock) puts a stock build
  back.
- **Any other build**: firebreak stops, and nothing is written to slot A.
  TWRP is in slot B; [Restore stock](#restore-stock) puts a stock build
  back.

TWRP, and the loaders that run in the Echo's RAM, are made from the 8888 OTA
whatever the Echo holds: firebreak's patches were made for the U-Boot all six
ship. An Echo that is already rooted keeps the build it runs. To move it to
8888, put stock 8888 back on both slots first with
[Restore stock](#restore-stock), then unlock again.

`unlock` on an Echo in rooted Fire OS roots it again, through the loader and
TWRP, where layers are given or its adb is not what the run asks for: locked
where the run was given `--insecure-adb`, or open where it was not.
Otherwise the run says the Echo is rooted and writes nothing.

## The eFuse

An Echo's bootloader keeps a version in its eFuse for each kind of firmware
it starts: the TEE, the U-Boot, the SCP and the MCUPM. Before it starts an
image it reads the version the image declares. One that declares less than
the eFuse's is refused and never starts; one that declares more is burned
into the eFuse first.

Every one of the six builds declares the same versions, TEE 2, U-Boot 2, SCP
0 and MCUPM 0, with 1 for the bootloader, read from each OTA with
firebreak's own readers on 2026-12-14; [the devices doc](devices.md#cheesecake)
has it in full. So no listed build is refused after another has run. The
route writes no TEE, no SCP, no MCU firmware and no bootloader, and the two
U-Boot images it writes declare what stock's does. Before `stock` writes
anything, and before the unlock writes slot A, firebreak reads in TWRP the
version each of the Echo's two U-Boot volumes declares, and stops where the
build's declares less:

> Fire OS 8888's U-Boot declares anti-rollback version 1, below the 2 this
> Echo's firmware already runs, so its eFuse would refuse it. Nothing was
> written

No raw partition is read for it. It is there for firmware firebreak has not
read, should its U-Boot declare more: running it raises the eFuse, and the
bootloader would then refuse every listed build.

## If a run stops

Run the same command again, with the same layer if you gave one. firebreak
looks at what the Echo is doing and carries on from there: a bootloader left
in the Echo's RAM is used, an existing backup is kept, and a volume that
already holds its image is not written twice. If rooted Fire OS does not
start and nothing shows on USB, run the command again too: it starts the
Echo in its bootloader and puts TWRP back.

### If TWRP does not answer

After the Echo restarts into slot B, firebreak waits up to three minutes for
TWRP's adb. When it gives up, it says which case this computer sees:

- **The Echo is on USB as `18d1:d001`, and adb does not see it.** TWRP is
  running, and firebreak says so during the wait as well. On Windows, adb
  has no driver it can use: give the Echo the driver you gave the fastboot,
  as [the Cannoli guide](cannoli.md#if-twrp-does-not-answer) says. TWRP takes
  adb from any computer, so another computer finishes the install too.
  Leave the Echo as it is and run the same command again: it carries on
  from TWRP.
- **The Echo is on USB as `18d1:d001`, and adb answers, but not as the TWRP
  firebreak wrote.** The message says what adb answered.
- **The Echo is on USB as something else, `1949:0670` for one.** That is
  this Echo's fastboot: the recovery did not start. On a Brownie the
  bootloader does not run what this route writes to `uboot_b`, and should a
  Cheesecake do the same, it starts stock from slot B instead and shows
  itself here.
- **Nothing from the Echo is on USB.** The recovery did not start, or it
  started without its USB: check the soldered wires and try another USB
  port.

In the last three cases nothing has been written to slot A. Keep slot B
selected and run the command again, which restarts into TWRP. If it fails
the same way, [the troubleshooting guide](troubleshooting.md#an-echo-dot-5th-or-4th-generation-whose-twrp-does-not-answer)
has more: how to tell which bootloader answered, and the way back to stock
Fire OS. On a Cheesecake that has not run either.

### What `fastboot getvar product` answers

It names the program the Echo is running, not its board:

| Answer | What is running |
| --- | --- |
| `cheesecake` | firebreak's `access` loader, started in the Echo's RAM |
| `cheesecake-bcb-1` | firebreak's slot loader, started in the RAM, once its write of the selected slot has succeeded: the BCB is the bootloader control block |
| `cheesecake-lgoprb-v4` | the Echo's own bootloader |
| `cheesecake-lgoprb-v4-?` | the slot B loader firebreak wrote, which starts the recovery |
| `cheesecake-keys-…` | the rooted slot A bootloader firebreak wrote |

Do not use TWRP's generic wipe, format, or ZIP installation on this Echo.
Those operations have not been validated for Cheesecake's NAND layout.

## Restore stock

```sh
uv run firebreak stock --device cheesecake
```

This puts the stock 8888 system, boot image and U-Boot back on both slots
from the OTA, read back and compared, and selects slot A. It works from
TWRP, from rooted Fire OS and from an Echo that shows nothing on USB. TWRP
and the rooted bootloaders go with it: afterwards the Echo is Amazon's own
on both slots, and the only way back in is the bootloader's USB loader.
Userdata is not touched, so a port that went on as a layer loses its files
in the system image and keeps its data under `/data`. The backup is not
needed for it.

To put another listed build back instead, name it:

```sh
uv run firebreak stock --device cheesecake 8349
```

`firebreak builds` lists the six, newest first: 8888, 8349, 8344, 8338,
8149 and 6562. Each is put back from its own OTA, with its own system and
boot image. All six ship one U-Boot, so with one of them `stock` writes what
it writes with no build, under another system and boot image. All six
declare the same anti-rollback versions, so [the eFuse](#the-efuse) refuses
none of them after another has run, and firebreak reads the Echo's own
versions before it writes to be sure of it. Each build asks first, since no
Cheesecake has yet been restored to one. TWRP, and the loaders that run in
the Echo's RAM, are made from the 8888 OTA whatever the build. The U-Boot
`stock` writes is the build's own, unpatched.

## What has run on a Cheesecake

Nothing. No Cheesecake has been opened for this route, none has been asked
what its bootloader or its loader reports, and no byte of it has been
written to one.

Read on a computer, on 2026-12-14, with firebreak's own readers:

- **The six OTAs**, each whole: every image matches its manifest and the
  partition table, and all six ship one bootloader, U-Boot, TEE, SCP and
  MCU firmware.
- **The anti-rollback versions** all six declare: TEE 2, U-Boot 2, SCP 0,
  MCUPM 0, and 1 for the bootloader.
- **Cheesecake's U-Boot against Cannoli's.** Over the first 640 KiB of each
  payload, 154036 instructions are the same bytes, 7164 differ only in the
  address or the immediate each names, and one reads a field of a structure
  at another offset; every branch and call lands at the same offset in both.
  Its strings and its device tree lie at other addresses.
- **The five loaders**, made from the 8888 OTA's U-Boot under Cheesecake's
  own key. The builder that makes them makes Cannoli's five from Cannoli's
  U-Boot byte for byte as published, and each of Cheesecake's declares the
  version stock's does.
- **The recovery image**, which firebreak's packer and the recovery tree's
  make alike from the same ramdisk over Cheesecake's stock boot image:
  13127680 bytes.
- **The seven files the root edits**, each edit applied to the 8888 image's
  own files. Four of them are byte for byte Cannoli 8349's.
- **The USB ids** of the rule: `1949:0670`, in the U-Boot payload, and
  `1949:0678`, in the system's `init.project.rc`.
- **The route's make stage**, run on a computer with nothing plugged in: from
  the pinned OTA and the four archives it made the recovery image and the
  five loaders, under the names the loader stage flashes.

Assumed from Cannoli, where no Cheesecake has been asked:

- **The USB pads**, as [Connect USB](#connect-usb) says.
- **Slot B's sizes**: `boot_b` 13676544 bytes and `uboot_b` 1032192, as
  Cannoli's units report them. The Echo's own loader reports a Cheesecake's
  before anything is flashed, and the run stops where they differ: the
  recovery image has to fit the first.
- **The bootloader runs the recovery loader written to `uboot_b`.** On a
  Cannoli it does. On a Brownie it did not, which is why Brownie's is
  started in the RAM instead.
- **The button hook** reads Volume Up where Cannoli's does, over the fourth
  I2C bus at address `0xf0`, on pins `SDA4` and `SCL4`, which stock's tree
  leaves alone and the hook's tree muxes to the bus.
- **The board boots its PVT recovery configuration**,
  `cheesecake-pvt-recovery`, whose device tree is the DVT's. An Echo of
  another revision would want its own.
- **The clock display** is driven by nothing in this recovery. What a
  running TWRP shows on it has not been seen.

Until a Cheesecake has run each, treat a first run as a test.
