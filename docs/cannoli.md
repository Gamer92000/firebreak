# Root an Echo Dot (5th Generation)

Use this guide for **Cannoli, NS6575/build 8349**. firebreak puts rooted
stock Fire OS in slot A and headless TWRP in slot B, and keeps userdata.
Once the install has finished, hold Volume Up during power-on to enter the
recovery. The bootloader that holds Volume Up is the one firebreak writes to
slot A at the end, so the button does nothing until then. There is
nothing to build: firebreak downloads the few pieces it needs, each pinned
by hash, and makes the rooted system image itself, on this computer. Run it
from a checkout of this repository, as `uv run firebreak`: the firebreak on
PyPI has no Cannoli.

> [!IMPORTANT]
> Community supported. This Echo's route is kept by its author,
> Gamer92000, not by firebreak's maintainer, who has not tested it. It
> needs a soldered USB connection. Its rooted Fire OS and its TWRP take adb
> from any computer: there is no adb key. [What has run on an
> Echo](#what-has-run-on-an-echo) is listed at the end.

Cannoli stores its firmware in NAND UBI volumes and has no published amonet
unlock, so it has a route of its own, `unlock --device cannoli`, declared as
a device plugin like the others. [The implementation
notes](unlocking.md#cannoli) explain the boot chain and credit the research
and software used.

## Connect USB

USB is exposed on the 3×3 matrix of gold test pads in a recess behind the
base's rubber foot: the matrix sits in a white silkscreen box between the
two large gold screw holes. Hold the board as it is printed, `FLEX SIDE` at
the top and a round pad just above the matrix. GND is the centre pad of
the nine, D− the pad straight below GND, and D+ the corner pad to the left
of D−. Held the other way up, the same words pick D− and D+ on the other
side of GND.
[This visualization][visualization] shows the pads, and [Echo Dot Assist's
guide][eda-pads] draws the board as printed.

1. Disconnect power and USB.
2. Solder D+, D−, and ground to a USB cable or breakout. Leave the cable's
   5 V wire disconnected from these pads.
3. Insulate the connections and connect USB to the host. The Echo is
   powered from its own adapter; firebreak asks for that power to be cut
   and connected again each time it needs the Echo's bootloader.

The same three wires are the way back in if rooted Fire OS ever fails to
start: firebreak starts the Echo in its bootloader and puts TWRP back.

[visualization]: https://www.briandorey.com/post/echo-dot-5th-gen-smart-speaker-teardown#gallery-7
[eda-pads]: https://github.com/Gamer92000/echo-dot-assist/blob/main/devices/cannoli/README.md#1-open-the-dot-and-wire-usb

## Prepare the host

With the [prerequisites](../README.md#install) installed, one rule lets
firebreak reach the Echo's bootloader over USB. On Linux, from a checkout:

```sh
sudo groupadd -f plugdev
sudo install -m 644 contrib/73-cannoli.rules \
  /etc/udev/rules.d/73-cannoli.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Log out and back in if your account was added to either group. A user at
the machine needs neither: `TAG+="uaccess"` in `contrib/73-cannoli.rules`
covers a local desktop session, and the groups matter over SSH or on a host
without systemd's `uaccess`.

On Windows, running `uv run firebreak` natively rather than in WSL is reported
to be what catches the bootloader's short USB window: pyserial sees it as a
COM port at once, where a USB bridge in WSL does not attach in time. Fastboot
there needs Amazon's vendor ID in `%USERPROFILE%\.android\adb_usb.ini`
(`0x1949`) and Android's bootloader driver.

TWRP does not come up as an Amazon or a MediaTek device: it is Google's
`18d1:d001`, named `Cannoli-TWRP`. Installs have run from native Windows
with it answering adb, and installs have stopped there without it answering:
[If TWRP does not answer](#if-twrp-does-not-answer) says what firebreak
reports in each case. Keep the Echo off Wi-Fi until it is rooted, so an
update cannot replace the supported firmware.

## What firebreak downloads

Every piece is fetched from a fixed URL and checked against its SHA-256 and
size before anything is written. None of it is Amazon's except the OTA.

| Piece | Where from | What it is |
| --- | --- | --- |
| The 8349 OTA | Amazon's own server, as for every device | the stock system, boot, bootloader, TEE, SCP and MCUPM images |
| `twrp-cannoli-<version>-<date>.zip` | [the recovery's release][recovery] | the TWRP ramdisk and its headless graphics library; firebreak packs the recovery image around Amazon's stock kernel |
| `adbd-<hash>.zip` | [the recovery tree's release][recovery] | the daemon that gives rooted Fire OS its root adb shell; built from AOSP |
| `ubivol.img` | the same release | the helper recovery uses to write and read back UBI volumes |
| `cannoli-tools-<hash>.zip` | the same release | `magiskpolicy`, which patches the SELinux policy in recovery's memory: the one program of this route the Echo runs there |

The pieces live in firebreak's cache, so a second run downloads nothing.
The [recovery tree][twrp-builder] builds the four archives from pinned
sources; a maintainer publishes them, and nobody who roots an Echo needs that
repository.

[recovery]: https://github.com/Gamer92000/twrp_device_amazon_cannoli/releases
[twrp-builder]: https://github.com/Gamer92000/twrp_device_amazon_cannoli

## Unlock and root

```sh
uv run firebreak unlock --device cannoli
```

Nothing needs to be plugged in yet. firebreak downloads what it needs, asks
before the first write, then walks you through the Echo's bootloader three
times: it asks for the Echo's power to be cut, starts listening on USB, and
the power is connected again. The bootloader answers on USB for under a
second after power-on, so it only works in that order.

Then, by itself:

1. Slot B gets TWRP and the bootloader that starts it, and the Echo restarts
   into it.
2. Slot A, slot B and the boot metadata are backed up to this computer, in
   `<data>/firebreak-backups/cannoli-<serial>`, where `<data>` is
   `~/.local/share` on Linux. A later run of the same Echo reuses it.
3. firebreak reads the stock system image out of the OTA, on this computer,
   keeping every owner, mode and SELinux label, and rewrites the files that
   root it, exactly as the OS builder did. The one file it does not make
   itself is the SELinux policy: recovery patches that with `magiskpolicy`,
   in its own memory, and hands it back. Then firebreak writes the image
   again, reads it back and compares it, pushes it to recovery, and has the
   Echo's own kernel mount it and read the changed files back. Nothing of
   this needs room on the Echo, whose data partition is too small to unpack
   an image on: a few seconds on the computer.
4. Slot A gets that image, the stock boot image and the rooted bootloader,
   each read back and compared, and the bootloader selects slot A. Then
   firebreak waits for the new system's adb, for up to 10 minutes: a first
   boot after a new image is slow.

> [!NOTE]
> A running TWRP keeps this Echo's ring turning: that is the kernel's own
> boot animation, which nothing in this recovery turns off, and no sign that
> TWRP failed. TWRP is on USB as `18d1:d001`, `Cannoli-TWRP`, and nothing is
> written while firebreak waits for it.

Every write is read back and compared, and slot B is checked unchanged
before slot A is ever selected. `--force` skips the questions. With another
adb device plugged in too, name this Echo with `ANDROID_SERIAL`.

Rooted Fire OS has a root adb shell over USB that asks for no key; its
network listener stays off. SELinux stays enforcing, with only the root `su`
domain permissive. The system starts no updater service and blocks Amazon's
update hosts.

## A port on top: layers

What the command above installs is Amazon's own Fire OS with root, nothing
of any other project in it. A port for the Echo can go on in the same run,
as a **layer**: a ZIP with a manifest, `overlay.json`, that says what goes
into the image and how. [Echo Dot Assist][eda] ships one beside its update
bundle, made from that same bundle, so a Dot is rooted and has the port on
it in one go:

```sh
uv run firebreak unlock --device cannoli --overlay hassmic-cannoli-overlay.zip
```

`--overlay` may be given more than once; the layers go on in the order
given. Each layer is read when the command starts, and one that is missing
or is not a layer stops firebreak before the Echo is touched. Without a
layer the image is plain rooted stock, and `stock --device cannoli` takes
no layer.

A manifest names three things:

- **Files**, each with its place in the image and its mode. A file takes its
  owner and its SELinux label from a node the stock image holds already, the
  one its `like` names: `system/bin` for a system program, `init.rc` for an
  init file. The directories of its place are made the same way. A file the
  image holds already is refused unless the manifest says to replace it.
- **Init files** to import, after firebreak's own.
- **Policy steps**, run after firebreak's root rules: statements for
  `magiskpolicy`, or a *mirror script*, which is given the policy's rules as
  `magiskpolicy` prints them and writes statements to apply.

> [!WARNING]
> A mirror script runs on this computer, as firebreak does. Take a layer
  from somewhere you trust, as you take the port itself.

What a layer puts in is checked like the rest: the files it added are among
those the Echo's kernel reads back before anything is written. The format is
described in full at the top of `firebreak/overlay.py`, and a port that
wants to ship a layer has an example in [Echo Dot Assist's packing
script][eda-overlay].

[eda]: https://github.com/Gamer92000/echo-dot-assist
[eda-overlay]: https://github.com/Gamer92000/echo-dot-assist/blob/main/scripts/overlay.py

## A factory unit on the 2022 launch firmware

A unit still on the 2022 launch firmware cannot boot the rooted system: its
TEE, SCP and MCUPM predate 8349. firebreak sees this from recovery, after
slot B is installed, and asks one question before it writes:

> upgrade nine Cannoli volumes to stock 8349, which is one-way: the first
> 8349 TEE boot burns the anti-rollback eFuse

That upgrade is one-way. An Amazon OTA to 8349 makes the same commitment;
the 2022 firmware cannot return afterwards. firebreak writes the nine
volumes from the pinned OTA, reads the protected ones back, and then writes
the bootloader's four raw partitions, with recovery's own `flash_image`, and
only those that differ from 8349's: a
launch unit's bootloader does not start the 8349 SCP, which leaves the light
ring dark. The install then continues by itself. A unit someone upgraded
with the earlier `cannoli-upgrade` command gets the bootloader written
during the install, with a question of its own, since nothing in that is
one-way.

## If a run stops

Run the same command again, with the same layer if you gave one. firebreak
looks at what the Echo is doing and carries on from there: a bootloader left
in the Echo's RAM is used, an existing backup is kept, and a volume that
already holds its image is not written twice. If rooted Fire OS does not
start and nothing shows on USB, run the command again too: it starts the
Echo in its bootloader and puts TWRP back.

### If `Fastboot reported failure` follows a write

A firebreak from before 2026-12-09 stops with `ERROR: Fastboot reported
failure` at `write TWRP to slot B` when its fastboot is Google's
platform-tools 37.0.3, although the Echo took the write. That fastboot reads
the start of its `super` partition before any flash and prints `FAILED` when
the Echo's bootloader cannot answer, and firebreak read that word as the
write's answer. Update firebreak and run the same command again: it goes by
fastboot's exit status and its last answer now. One reader went past it with
fastboot 34, from Ubuntu's package. From a firebreak of 2026-12-09 on, that
message means fastboot itself failed, and it names fastboot's last line.

### If TWRP does not answer

After the Echo restarts into slot B, firebreak waits up to three minutes for
TWRP's adb. When it gives up, it says which case this computer sees:

- **The Echo is on USB as `18d1:d001`, and adb does not see it.** TWRP is
  running, and firebreak says so during the wait as well. On Windows, adb
  has no driver it can use: give the Echo the driver you gave the fastboot,
  in Device Manager: Update driver, Browse my computer, Let me pick, then
  Android ADB Interface or Android Bootloader Interface. That has not yet
  been done on a Dot. TWRP takes adb from any computer, so another computer
  finishes the install too. Leave the Echo as it is and run the same command
  again: it carries on from TWRP.
- **The Echo is on USB as `18d1:d001`, and adb answers, but not as the TWRP
  firebreak wrote.** The message says what adb answered.
- **The Echo is on USB as something else, `1949:0660` for one.** That is a
  bootloader's fastboot: the recovery did not start.
- **Nothing from the Echo is on USB.** The recovery did not start, or it
  started without its USB: check the soldered wires and try another USB
  port.

In the last three cases nothing has been written to slot A. Keep slot B
selected and run the command again, which restarts into TWRP. If it fails the
same way, [the troubleshooting guide](troubleshooting.md#an-echo-dot-5th-or-4th-generation-whose-twrp-does-not-answer)
has more: how to tell which bootloader answered on a Cannoli, and the way
back to stock Fire OS.

### What `fastboot getvar product` answers

It names the program the Echo is running, not its board. The recovery is
Amazon's own kernel over the device tree that stock's own configuration
boots, with TWRP's ramdisk in place of Amazon's: no board revision is
missing from it.

| Answer | What is running |
| --- | --- |
| `cannoli` | firebreak's `access` loader, started in the Echo's RAM |
| `cannoli-bcb-1` | firebreak's slot loader, started in the RAM, once its write of the selected slot has succeeded: the BCB is the bootloader control block |
| `cannoli-lgoprb-v4` | the Echo's own bootloader |
| `cannoli-lgoprb-v4-?` | the slot B loader firebreak wrote, which starts the recovery |
| `cannoli-keys-…` | the rooted slot A bootloader firebreak wrote |

So an Echo that answers `cannoli-bcb-1` in fastboot is one firebreak
supports, with its slot loader running. That is no board revision.

Do not use TWRP's generic wipe, format, or ZIP installation on this Echo.
Those operations have not been validated for Cannoli's NAND layout.

## Restore stock

```sh
uv run firebreak stock --device cannoli
```

This puts the stock 8349 system, boot image and bootloader back on both
slots from the OTA, read back and compared, and selects slot A. It works
from TWRP, from rooted Fire OS and from an Echo that shows nothing on USB.
TWRP and the rooted bootloaders go with it: afterwards the Echo is Amazon's
own on both slots, and the only way back in is the bootloader's USB loader.
Userdata is not touched, so a port that went on as a layer loses its files
in the system image and keeps its data under `/data`. The backup is not
needed for it.

## What has run on an Echo

The install this guide replaces, which wrote a bundle built on a PC, has
rooted Echo Dots; the loaders, the recovery sources and the edits to the
system are the same ones here.

On one Dot, on 2026-12-01, this route ran from end to end. `stock` wrote
Amazon's stock 8349 system, boot image and bootloader to slot A, compared
with the OTA's afterwards, and by the same writes to slot B, and the Dot came
up in stock Fire OS. Then `unlock`, with Echo Dot Assist's layer: the
bootloader took firebreak's own loaders over its USB loader; the published
recovery booted; slot A, slot B and the boot metadata were backed up to the
computer; the published tool patched the policy in recovery's memory; the
image was built on the computer; the Dot's kernel mounted it through a loop
device and read every changed file back, alike; slot A got it with the stock
boot image and the rooted bootloader, and the Dot rebooted into it: root adb
over USB that asks for no key, SELinux enforcing, and the port running out of
the image and answering.

Three runs that day stopped first, each on something only a Dot could show,
and each is fixed: an image has to end on a 4 KiB boundary, as mksquashfs
pads it, or a block device cuts its last sector off and the kernel refuses
it; this recovery's toybox gives a loop device only to `losetup -fs`; and the
route had gone back into the bootloader 20 s into the first boot, instead of
waiting for the new system's adb as it does now, for up to ten minutes. A run
that stops is picked up by running the command again, as that Dot showed.

Not yet run on an Echo:

- `stock` writing slot B: slot A's images were compared with the OTA's after
  that run, slot B's not, since `unlock` wrote TWRP there next;
- the firmware upgrade and the bootloader step, on a unit that needs them;
- any Dot but that one;
- Windows with this recovery. Two installs ran end to end from native
  Windows on the earlier route, with TWRP answering adb (2026-11-18 and
  2026-11-26). On this one, two Dots on Windows stopped after the restart
  into TWRP, with the ring turning and `adb devices` empty (2026-12-04 and
  2026-12-08), and the first finished from a MacBook. Neither report said
  what Windows had listed, which is what tells a driver adb cannot use from
  a recovery that did not start: firebreak's wait says so now.

Until each has, treat a first run as a test: keep the soldered connection,
and expect to run the command again rather than lose the Echo.
