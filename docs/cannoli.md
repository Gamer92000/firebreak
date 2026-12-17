# Root an Echo Dot (5th Generation)

Use this guide for **Cannoli, NS6575/build 8349**, and for **6575.1/build
8888**: the same route roots a Dot on 8888 on 8888, as
[a Dot on build 8888](#a-dot-on-build-8888) says, and `stock` puts back any
of the eight builds firebreak lists. firebreak puts rooted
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
> needs a soldered USB connection. Its rooted Fire OS takes adb from this
> computer's key alone, unless `--insecure-adb` opens it to any computer;
> its TWRP takes adb from any computer. [What has run on an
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
| The 8349 OTA | Amazon's own server, as for every device | the stock system, boot, bootloader, U-Boot, TEE, SCP and MCUPM images; downloaded whatever build `stock` puts back, since TWRP and the loaders are made from it |
| Another build's OTA, where `stock` is given the build | the same | that build's own stock images |
| `twrp-cannoli-<version>-<date>.zip` | [the recovery's release][recovery] | the TWRP ramdisk and its headless graphics library; firebreak packs the recovery image around Amazon's stock kernel |
| `adbd-<hash>.zip` | [the recovery tree's release][recovery] | the daemon that gives rooted Fire OS its root adb shell; built from AOSP |
| `ubivol.img` | the same release | the helper recovery uses to write and read back UBI volumes |
| `cannoli-tools-<hash>.zip` | the same release | `magiskpolicy`, which patches the SELinux policy in recovery's memory: the one program of this route the Echo runs there |

The pieces live in firebreak's cache, so a second run downloads nothing.
The [recovery tree][twrp-builder] builds the four archives from pinned
sources; a maintainer publishes them, and nobody who roots an Echo needs that
repository. `stock 8888` downloads the 8888 OTA as well, for the system and
the boot image it puts back; so does `stock` with any other build it is
given, and for the firmware a build before 8149 puts back. TWRP, and the
loaders that run in the Echo's RAM, are made from the 8349 OTA whatever the
build.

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

Rooted Fire OS has a root adb shell over USB that takes this computer's adb
key alone: the image carries it as `/adb_keys`, so firebreak reads
`~/.android/adbkey` before anything is written, and starts adb once to make
one where there is none. Another computer is refused, and `unlock` from
there roots the Dot again through the loader, with that computer's key.
`unlock --device cannoli --insecure-adb` leaves the root shell open to any
computer, with no key. Either way its network listener stays off. TWRP
takes adb from any computer. No locked image has run on a Dot yet: if the
first boot's adb refuses this computer, the run stops and says to run the
command again with `--insecure-adb`, since a plain run would lock it the
same way. SELinux stays enforcing, with only the root
`su` domain permissive. The system starts no updater service and blocks
Amazon's update hosts.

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
given. Each layer is read when the command starts, and one that is missing,
is not a layer or names no Fire OS build stops firebreak before the Echo
is touched. Without a layer the image is plain rooted stock, and
`stock --device cannoli` takes no layer.

A layer is made for one Fire OS build, and its manifest must name it: a
port is built against one system's programs. `unlock` puts that build on
the Dot before it bakes the layer in, whatever the Dot held: the question
before its first write names the build, and so does the run where that is
not the build the Dot runs. So a Dot on 8888, given a layer made for 8349,
comes out on rooted 8349 with the port on it. A layer may name only a build
firebreak lists for the Dot and roots where it stands, every build from
8149 on, and layers made for more than one build are refused. Without a
layer the Dot keeps the build it runs, as
[a Dot on build 8888](#a-dot-on-build-8888) says.

A layer goes into the image while slot A is written, which a run does from
TWRP. On a Dot in rooted Fire OS the command takes the Dot into TWRP
through the loader, as it does a stock Dot, and roots it again with the
layer, as [Run again on a rooted Dot](#run-again-on-a-rooted-dot) says.

A manifest names four things:

- **The Fire OS build** the layer is made for, as `firebreak builds` names
  it.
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
> A layer's files go into the Echo's system, and its mirror script runs in
  the Echo's recovery, on no computer. Take a layer from somewhere you
  trust, as you take the port itself.

What a layer puts in is checked like the rest: the files it added are among
those the Echo's kernel reads back before anything is written. The format is
described in full at the top of `firebreak/overlay.py`, and a port that
wants to ship a layer has an example in [Echo Dot Assist's packing
script][eda-overlay].

[eda]: https://github.com/Gamer92000/echo-dot-assist
[eda-overlay]: https://github.com/Gamer92000/echo-dot-assist/blob/main/scripts/overlay.py

## Run again on a rooted Dot

`unlock` on a Dot in rooted Fire OS roots it again, through the loader and
TWRP, where the image slot A holds is not what the run asks for:

- **Layers are given**: the layers' build goes on with the layers in it.
- **The Dot runs a build firebreak lists that is older than 8349**, 8149,
  8338 or 8344: firebreak asks first, then puts rooted 8349 in its place,
  as an unlock puts the newest build on firebreak's other Echoes. That keeps
  the Dot's setup and the rest of `/data`, but replaces its system, so
  anything added there, a layer among them, has to be put on again. The
  question names TWRP's write to slot B too, and `--force` answers for it.
  A Dot on 8349 or 8888 has nothing newer to take.
- **Its adb is not what the run asks for**: locked where the run was given
  `--insecure-adb`, or open where it was not. The Dot's own build is rooted
  again, with the adb asked for.

A Dot locked to another computer's key refuses this one, and firebreak says
so: `unlock` roots it again the same way, with this computer's key, and
`stock` puts stock back through the loader as it does from rooted Fire OS.

Otherwise the run says the Dot is rooted and writes nothing. The way back
in is a first unlock's: the power cut, slot B's TWRP written again, and the
same checks. The backup is the one the first unlock made on this computer,
whichever recovery release it was made under: a later release's TWRP does
not make it refused. One made for another unlock is refused, with
`Resume requires a backup made for this unlock`. On a computer that holds
none, the run backs up the Dot as it finds it, rooted. A run that stops
after it was asked about 8349, before slot A is written, roots the build
slot A holds when run again from TWRP, and says so: run the command again
from rooted Fire OS to be asked again. None of this has run on an Echo.

## The eFuse

A Dot's bootloader keeps a version in its eFuse for each kind of firmware it
starts: the TEE, the U-Boot, the SCP and the MCUPM. Before it starts an image
it reads the version the image declares. One that declares less than the
eFuse's is refused and never starts; one that declares more is burned into
the eFuse first. The bootloader's own version is burned upward only. So a
Dot that has run a newer firmware may be left unable to start an old one
that is written back to it.

firebreak writes no build the eFuse would refuse. Before `stock` writes
anything, before the unlock's firmware upgrade does, and before the unlock
writes its bootloader and slot A, it reads in TWRP
the version each of the Dot's own images declares, and stops where the
build's TEE, U-Boot, SCP, MCUPM or bootloader declares less:

> Fire OS 8349's TEE declares anti-rollback version 2, below the 3 this
> Echo's firmware already runs, so its eFuse would refuse it. Nothing was
> written

An image that is no firmware firebreak can read declares nothing, so a Dot
whose volumes hold no usable image is stopped for nothing. A read that fails,
or that adb cuts short, stops the run with nothing written. Where `stock`
writes an image of a kind that declares more than the Dot's own, or the
Dot's declare none firebreak can read, as on a factory unit, its question
says the write may be one-way and names the kinds, as the upgrade's
question does.

Every build firebreak lists declares the same versions, TEE 2, U-Boot 2, SCP
0 and MCUPM 0, with 1 for the bootloader, read from each OTA with
firebreak's own readers; [the devices doc](devices.md#cannoli) has it in
full. So no listed build is refused after another has run, and the check
stops nothing among the eight. It is there for a build firebreak has not
read, should its firmware declare more: running it raises the eFuse, and the
bootloader would then refuse every listed build.

### A factory unit on the 2022 launch firmware

A unit still on the 2022 launch firmware cannot boot the rooted system: its
TEE, SCP and MCUPM predate 8349. firebreak sees this from recovery, after
slot B is installed, and asks one question before it writes:

> upgrade nine Cannoli volumes to stock 8349, which is one-way: the first
> 8349 TEE boot burns the anti-rollback eFuse

Where the Dot's `mcupm_a`, `scp_a`, `tee1` and `tee2` match the one reading
firebreak has of that firmware, taken on a factory unit and sent in
with [PR #1](https://github.com/Gamer92000/gamer-firebreak/pull/1), one line
before the question says the Dot carries the launch firmware, as read on one
unit. The Dot is brought to 8349 all the same: a build no survey has read is
not rooted in place.

That upgrade may be one-way. The 2022 firmware is in no OTA firebreak can
read, so what its images declare is not known, and a unit that has run
8349's firmware may find the 2022 firmware refused afterwards. An Amazon OTA
to 8349 takes the same step. No listed build after 8349 declares more than
8349 does, so none of them raises the eFuse again. firebreak writes the nine
volumes from the pinned OTA, reads the protected ones back, and then writes
the bootloader's four raw partitions, with recovery's own `flash_image`, and
only those that differ from 8349's: a
launch unit's bootloader does not start the 8349 SCP, which leaves the light
ring dark. The install then continues by itself. A unit someone upgraded
with the earlier `cannoli-upgrade` command gets the bootloader written
during the install, with a question of its own. The bootloader burns its
own version into the eFuse, upward only, so where the Dot's declares less
than 8349's, or nothing firebreak can read, that question says the write
may be one-way.

## A Dot on build 8888

Dots ship on, and Amazon updates them to, **8888, Fire OS 6575.1**.
`unlock --device cannoli` roots a Dot on 8888 on **8888**, as it roots a Dot
on 8349 on 8349. Where firebreak's other Echoes keep a build from 8349 on,
this route keeps one from 8149 on: every build from 8149 on ships 8349's
firmware.

In TWRP, firebreak tells which build slot A holds by hashing its boot image
against the builds the survey read. Then:

- **8149 or newer**: rooted on that build. The rooted system image is made on
  this computer from that build's own OTA, and that build's stock boot image
  goes back on.
- **Before 8149, or the 2022 firmware**: rooted 8349 is put on it, as every
  Dot was before. Such a Dot has another TEE, and 7577, 6562 and 4936
  another U-Boot and bootloader than the loaders' patches were made for.
  Its TEE, SCP and MCUPM are brought up to 8349's first, with the question
  about the eFuse.
- **A boot image left half-written**, as a run that stopped while it wrote
  `boot_a` leaves it, or an empty `boot_a`: rooted 8349 is written over it,
  or the build a layer names, and firebreak says so. That needs the backup
  the stopped unlock made on this computer, since none can be made of a
  half-written slot; without it firebreak stops with nothing written, and
  [Restore stock](#restore-stock) puts a stock build back.
- **Any other build**: firebreak stops, and nothing is written to slot A.
  TWRP is in slot B; [Restore stock](#restore-stock) puts a stock build back.

8149, 8338, 8344 and 8888 ship 8349's bootloader, U-Boot, TEE, SCP and MCUPM
byte for byte; only their boot images and their systems are their own. So
firebreak's loaders fit each of them unchanged, and the question about the
eFuse goes only to a Dot whose TEE, SCP and MCUPM are not 8349's. Read from
their OTAs on 2026-12-13: 7577's U-Boot differs from 8349's in 32 bytes,
all of them its version, date and build number, and every patch fits it at
its offset, but its TEE and its bootloader are another's. 6562's U-Boot and
4936's are other builds: 7 and 5 of the 71 changes in the five patch
tables do not find their bytes in them where they were made to go.

One question is new on a Dot on any build but 8349. No Dot has yet run rooted
8149, 8338, 8344 or 8888, and firebreak says so before it writes it;
`--force` answers for it. TWRP is made from the 8349 OTA whatever the Dot
holds.

A Dot that is already rooted on 8349 stays there, since `unlock` keeps the
build it runs. To move it to 8888, put stock 8888 back on both slots first
with [Restore stock](#restore-stock), then unlock again. A Dot rooted on
8149, 8338 or 8344 is asked whether 8349 goes on in its place, as [Run
again on a rooted Dot](#run-again-on-a-rooted-dot) says.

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

This puts the stock 8349 system, boot image and U-Boot back on both slots
from the OTA, read back and compared, and selects slot A. Where the Dot's
bootloader, TEE, SCP or MCUPM is not 8349's, those are put back too, from
the same OTA; a Dot on 8149 or a later build has 8349's firmware already and
is written none of them. On a factory unit that is the same upgrade
[the unlock asks about](#a-factory-unit-on-the-2022-launch-firmware), and
the question before the first write says it may be one-way. It works from
TWRP, from rooted Fire OS and from an
Echo that shows nothing on USB. TWRP and the rooted bootloaders go with it:
afterwards the Echo is Amazon's own on both slots, and the only way back in
is the bootloader's USB loader. Userdata is not touched, so a port that went
on as a layer loses its files in the system image and keeps its data under
`/data`. The backup is not needed for it.

To put another listed build back instead, name it:

```sh
uv run firebreak stock --device cannoli 8888
```

`firebreak builds` lists the eight, newest first: 8888, 8349, 8344, 8338,
8149, 7577, 6562 and 4936. Each is put back from its own OTA, with its own
system and boot image. 8338, 8344 and 8888 ship 8149's firmware, as 8349
does, so with one of them `stock` writes what it writes with no build, under
another system and boot image. A build before 8149 brings its own bootloader,
TEE, SCP and MCUPM as well, where the Dot's differ. All eight declare the
same anti-rollback versions, so [the eFuse](#the-efuse) refuses none of them
after another has run, and firebreak reads the Dot's own versions before it
writes to be sure of it. Each build but 8349 asks first, since no Dot has
yet been restored to another with it. TWRP, and the loaders that run in the
Echo's RAM, are made from the 8349 OTA whatever the build: firebreak's
patches were made for 8349's U-Boot alone. The U-Boot `stock` writes is the
build's own, unpatched.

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

On 2026-12-11 a reader [reported][8888-report] the install on a Dot that
shipped on 8888, Fire OS 6575.1, from a MacBook with platform-tools 37.0.3:
`unlock --device cannoli --overlay`, the thirteen steps in about five minutes,
no question about the eFuse, and `Fire OS 6.5.7.5 (NS6575/8349), with root adb`
at the end, the port running. The firebreak of that day kept no build: it put
rooted 8349 on the Dot. So the report is of the loaders, the recovery and the
firmware checks on a Dot that was on 8888, and not of rooted 8888. That is one
Dot and one report. Read from the
8888 OTA on a computer, on 2026-12-13: its bootloader, U-Boot, TEE, SCP and
MCUPM hash as 8349's, its `init.fosflags.sh` is 8349's file, and the seven
edits apply to its system files.

[8888-report]: https://github.com/Gamer92000/echo-dot-assist/issues/355

Not yet run on an Echo:

- `stock` writing slot B: slot A's images were compared with the OTA's after
  that run, slot B's not, since `unlock` wrote TWRP there next;
- `stock` with any build but 8349, 8888 included: every image it writes was
  read from that build's OTA on a computer and checked against the survey,
  and none has been written to a Dot. For a build before 8149 that includes
  the TEE, SCP and MCUPM it puts back where the Dot's differ;
- the unlock keeping 8149, 8338, 8344 or 8888: the rooted image made from
  that build's system has booted on no Dot, nor has the read of a Dot's build
  by its boot image;
- a layer putting its build on a Dot: `unlock --overlay` on a Dot that runs
  another build, from stock or from TWRP, which is put on the layer's
  build, has run on a computer and on no Dot;
- the command run again on a rooted Dot, to put a layer on, 8349 in place
  of an older build, or another adb;
- the image locked to the computer's adb key: `/adb_keys` in it, with
  `ro.adb.secure=1`. Every Dot rooted before it had no key. That adbd reads
  `/adb_keys` and asks for a key by `ro.adb.secure` is read from its own
  strings, and the label from the stock policy and `file_contexts.bin`;
- the reads [the eFuse check](#the-efuse) makes in TWRP, of the version each
  of a Dot's images declares, and its refusal of a build: both have run on
  a computer against the images of all eight OTAs, and on no Dot;
- the firmware upgrade and the bootloader step, on a unit that needs them;
- any Dot but those two;
- Windows with this recovery. Two installs ran end to end from native
  Windows on the earlier route, with TWRP answering adb (2026-11-18 and
  2026-11-26). On this one, two Dots on Windows stopped after the restart
  into TWRP, with the ring turning and `adb devices` empty (2026-12-04 and
  2026-12-08), and the first finished from a MacBook. Neither report said
  what Windows had listed, which is what tells a driver adb cannot use from
  a recovery that did not start: firebreak's wait says so now.

Until each has, treat a first run as a test: keep the soldered connection,
and expect to run the command again rather than lose the Echo.
