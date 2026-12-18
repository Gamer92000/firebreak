# Root an Amazon Echo (4th Generation)

Use this guide for **Laser, NS6575/build 8349**, on Linux. firebreak puts rooted
Fire OS in slot A, with TWRP in slot B as the way back, and keeps userdata.
There is nothing to build: firebreak downloads the OTA and three pieces of
Laser's TWRP release, each pinned by hash, and makes the loaders, the TWRP
image and the rooted system image itself on this computer, as it does for a
Cannoli. Run it from a checkout of this repository, as `uv run firebreak`: the
firebreak on PyPI has no Laser.

> [!IMPORTANT]
> **This route has run on three Lasers**. On 2026-12-17, `unlock` from end
> to end, on 8349, on the Echo the bundle route had rooted before, then
> once more with a layer, and the rooted system was restarted and came back;
> on another Echo that day, by its tester's account, an `unlock` that
> firebreak refused, a `stock` that put 8349 back on both slots, and an
> `unlock` with a layer; and on a third, reported on 2026-12-18 by its
> tester's account as never rooted before, a `stock` and an `unlock` with a
> layer. Whether that second Echo had been rooted before is not yet known.
> What each run showed of the pieces the route assumed, and what has run
> nowhere, is listed under [What has run on a
> Laser](#what-has-run-on-a-laser). Its TWRP release is published, as
> `recovery-2026-12-18`, and pinned by hash. Keep the Echo's power within
> reach: the preloader's window is the
> way back in, and a run that stops is finished by running the command
> again. Read the next section first: the wrong loader image can brick the
> Echo, and the rules there are what this route is built on.
>
> Community supported. This Echo's route is kept by its author, Gamer92000,
> not by firebreak's maintainer, who has not tested it. Its rooted Fire OS
> takes adb from this computer's key alone, unless `--insecure-adb` opens it
> to any computer; its TWRP takes adb from any computer.

## Read first: how a laser gets bricked

Never edit a sealed loader in place. The FIT signature does not cover an
image's `data`, so a loader patched after sealing still verifies under the
preloader's key while its `hash-1` value no longer matches the payload.
The preloader checks exactly that and refuses the image. Flashed to **both**
`uboot` partitions, it leaves no loader that ever runs: black LEDs, a loop
before the kernel, and no console to show why. A loader that verifies is
not thereby a loader that boots.

Established on hardware (2026-11-26): every image with a stale data hash
completes the preloader transfer with a correct checksum and is then
refused (3 of 3: no `00 00`, or a non-zero reply); every image sealed
through the builder went through (8 of 8); the stale hash was the only
difference. The refusal reads as "BL2 response mismatch" right after the
checksum, which looks like a handshake problem and is not one. Fastboot
would write the same image without a word, because it verifies nothing it
writes.

Hard rules, non-negotiable, for any work here:

1. Only sealed images, ever: made from the stock loader by the code that
   patches it, which seals what it patches, never by editing a sealed file.
   Before any upload or flash, check `sha256(payload) == hash-1`. firebreak
   makes its two loaders from the OTA's own U-Boot with the patches the
   builder used, and checks each before it goes near the Echo: its data hash
   fresh, its signed stream equal to stock's, its signature under Amazon's
   key, and the whole image one that ran on a Laser. The preloader's verdict
   over its download port is a real one: an image it refuses there must never
   be written through fastboot.
2. Never flash both slots of a boot-critical partition in one step. Flash
   one slot, verify a full boot end to end, then mirror.
3. No image can be boot-tested before it is flashed, so never pretend one
   was. A RAM-loaded loader only ever sits in fastboot and cannot boot the
   device: it resets about 30 s after an attempt (seen 2026-11-26: three
   different RAM images, reset at 31.7, 31.8 and 31.8 s). The download
   path most likely leaves the secure monitor out, so the normal boot
   path's first call into it (`do_reset` is a PSCI `SMC`) hangs until the
   watchdog. That mechanism is inferred from the timing, not read out of
   the box. A `reboot` sent to a RAM loader hangs the same way, and the
   reset comes from the watchdog. What stands in for a test: sealed and
   hash-checked, the smallest possible diff from stock, the patched
   function's callers traced in the disassembly, and prior on-flash
   evidence for that exact patch.
4. Keep the loader's environment byte-identical to stock. Nothing good
   comes from editing it.
5. `bootcmd` ends with `;reset`, so a `bootm` failure is an unrecoverable
   loop. No prompt, no second chance, no console. There is **no UART on
   the laser board** (TM10 and TM11 are LED I2C).
6. A listed `0e8d:2000` port is not necessarily a listening preloader.
   After a refused image the preloader hangs until the watchdog resets the
   Echo about 30 s later, and the port stays enumerated and answers
   nothing until then. Only a power cycle or a reset gives a live one. A
   live download window lasts about 1.3 s after the port appears, and its
   tty node cannot be opened for its first ~100 ms.

An Echo whose loaders were both refused is not necessarily lost: its
preloader window still takes a sealed `access.img`, and that loader's
fastboot can write sealed stock loaders back. That way back is untried.

## Connect USB

Bring out USB the way you already did for fastboot, and keep the Echo's
power within reach. Each time it needs the Echo's preloader, firebreak asks
you to disconnect the power, starts its listener, and asks you to connect the
power so that it catches the brief `0e8d:2000` window. Holding the action
button while powering on enters the stock fastboot, which refuses every write
and which this route never writes through. The wires stay useful afterwards:
a rescue needs them too.

## Prepare the host

With the [prerequisites](../README.md#install) installed, one rule lets
firebreak reach the Echo's preloader over USB. On Linux, from a checkout:

```sh
sudo groupadd -f plugdev
sudo install -m 644 contrib/73-laser.rules \
  /etc/udev/rules.d/73-laser.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Log out and back in if your account was added to either group. A user at the
machine needs neither: `TAG+="uaccess"` in `contrib/73-laser.rules` covers a
local desktop session, and the groups matter over SSH or on a host without
systemd's `uaccess`. The rule names the three ids the route meets: the
preloader's `0e8d:2000`, the fastboot of the loader in the Echo's RAM,
`1949:02c0`, and the adb of rooted Fire OS, `1949:02c8`.

The computer needs about 2.5 GB of memory free: the stock system image is a
gigabyte, and firebreak builds the rooted one from it in memory.

On Windows none of the above is needed, and neither is WSL: firebreak makes
the rooted image in Python, so run the whole unlock natively, with adb and
fastboot on PATH, as the [README's Windows setup](../README.md#windows)
says. The loader's fastboot comes up as `USB\VID_1949&PID_02C0` and needs
Google's "Android Bootloader Interface" driver, which Device Manager files
under the manufacturer **TP-LINK**: assign it by hand where the run says the
loader's fastboot did not appear. [The troubleshooting
guide](troubleshooting.md#windows) has both. Of this route, the preloader's
window, the writes to slot B and TWRP's start have run on one Windows
computer, on 2026-12-18, and no write to slot A has: [the sixth
Laser](#what-has-run-on-a-laser) says what stopped it, an adb that cut the
image it sent. So before the first write from TWRP, firebreak sends a 1 KiB
probe through adb's stdin, and where the adb cuts it, each image goes to the
Echo as a file, in pieces, instead.

TWRP does not come up as an Amazon or a MediaTek device: it is Google's
`18d1:d001`, named `Laser-TWRP`, as on every Echo here. [If TWRP does not
answer](#if-twrp-does-not-answer) says what firebreak reports in each case.
Keep the Echo off Wi-Fi until it is rooted, so an update cannot replace the
supported firmware.

## What firebreak downloads

Every piece is fetched from a fixed URL and checked against its SHA-256 and
size before anything is written. None of it is Amazon's except the OTA.

| Piece | Where from | What it is |
| --- | --- | --- |
| The 8349 OTA | Amazon's own server, as for every device | the stock system, boot and U-Boot images; the loaders and the TWRP image are made from it, and `stock` puts it back |
| `twrp-laser-3.7.0_9-0-<date>.zip` | [the recovery's release][recovery] | the TWRP ramdisk and its headless graphics library; firebreak packs the recovery image around Amazon's stock kernel |
| `laser-adbd-<hash>.zip` | [the recovery tree's release][recovery] | the daemon that gives rooted Fire OS its root adb shell; built from AOSP |
| `laser-tools-<hash>.zip` | the same release | `magiskpolicy`, which patches the SELinux policy in TWRP's memory: the one program of this route the Echo runs there |

The three come from Laser's own release and none from Cannoli's or Brownie's:
the daemon and the policy tool hold their programs byte for byte, in archives
that name Laser. The pieces live in firebreak's cache, so a second run
downloads nothing. [The recovery tree][twrp-builder] builds the three
archives from pinned sources; a maintainer publishes them, and nobody who
roots an Echo needs that repository.

[recovery]: https://github.com/Gamer92000/twrp_device_amazon_laser/releases
[twrp-builder]: https://github.com/Gamer92000/twrp_device_amazon_laser

### The release

The three archives are published as the release `recovery-2026-12-18` of
[Laser's recovery tree][recovery] and are pinned in
`firebreak/devices/laser.py`: `RECOVERY`, `ADBD` and `TOOLS` name each by
its SHA-256 and size, so a file that differs from its pin is refused. The
recovery archive is a build of 2026-12-18, whose fstab names the
partitions a Laser gives, and the daemon and the tool were built on
2026-12-16 and are the archives of `recovery-2026-12-17`, byte for byte.
A run takes a piece from the cache where the
cache holds a file of that name whose SHA-256 is its pin, and downloads
it only where it does not. The runs of 2026-12-17 took all three from the
cache of the computer they ran on, copied there by hand before the
release existed: the first took the tree's recovery archive of 2026-12-16,
which had no script for the light ring, the later ones the archive of
2026-12-17. The run of 2026-12-18 took the recovery archive of that day
the same way, before its release existed. After each release went up, its
three files were downloaded again from their URLs and hashed to the pins.
`--check` needs none of the three.

## How the Echo is started in TWRP

Laser's stock fastboot refuses every flash command, so the route rides the
preloader. At power-on the preloader briefly exposes MediaTek's legacy USB
download, `0e8d:2000`. Through it firebreak uploads `access.img`: the stock
U-Boot FIT with its fastboot restriction check patched out and sealed again
under the preloader's own key. The loader in RAM then writes two partitions
and nothing else: `boot_b`, slot B's boot image, and `misc`.

TWRP is not a partition of its own on a Laser: stock's `recovery` partition
is 16 MiB of zeros that nothing loads. What starts a recovery is the stock
U-Boot itself, traced on 2026-12-16 in the 8349 OTA's image. When `misc`
begins with the bytes `boot-recovery`, it reads 12 MiB of the **active
slot's boot image** and starts that FIT's `laser-mt8512-recovery`
configuration: Amazon's own kernel and device tree, with the ramdisk of the
image. It never clears the trigger. So the route puts TWRP into slot B's
boot image, as Amazon's own boot FIT with three properties changed: its
ramdisk is TWRP's, the ramdisk's hash follows, and the image's default
configuration is the recovery one. Every signed stream of the stock image is
left as it is. Then `misc` selects slot B and asks for its recovery, you
power-cycle the Echo, and it comes up in TWRP. It comes back into TWRP at
every restart while slot B is selected, until `misc` selects slot A.

U-Boot reads 0x6000 blocks of 512 bytes, 12 MiB, of the boot image. The
stock kernel, the device tree and the FIT's own frames take 7,135,463 bytes
of it, which leaves **5,447,449 bytes for the ramdisk** as it is packed. So
Laser's TWRP has to stay as small as Brownie's: Brownie's ramdisk packs to
4,915,395 bytes, where Cannoli's, 6,904,106, and Cheesecake's, 6,904,667,
do not fit. Laser's tree is Cannoli's carried over, and built that way, on
2026-12-16, its ramdisk packed to 6,945,813 bytes, too large by 1,498,364,
and firebreak refused it before USB. The tree now leaves out what Brownie's
does, nano, bash, Python and MTP by four `TW_EXCLUDE_*` lines in its
`BoardConfig.mk`, and charger and keymaster's libraries by two of its
patches, and built that way its ramdisk packed to 4,946,852 bytes on
2026-12-16, 500,597 under the limit; with the light ring's script in it, as
the tree builds it since 2026-12-17, it packs to 4,949,592 bytes, 495,616
under. firebreak packs a ramdisk with lzma, and Laser's stock
kernel can unpack that: its embedded configuration has every initramfs
decompressor, and the kernel is Brownie's in all but 78 bytes of
17,510,400, the kernel that boots firebreak's TWRP on a Brownie. firebreak
stops before USB if the image it makes is larger than 12 MiB.

If TWRP does not come up, nothing has been written to slot A, and the Echo
boots stock again as soon as `--select-a` selects it:
[Laser's own options](#lasers-own-options) has it.

## Unlock and root

```sh
uv run firebreak unlock --device laser
```

Nothing needs to be plugged in yet. firebreak downloads what it needs and
asks before the first write, `install TWRP in slot B, then replace slot A
with rooted Fire OS`. It asks once more before slot A is written, since
8349 is not marked verified for a Laser until `stock` has run on one too.
Then, by itself:

1. You disconnect the power, press Enter and power the Echo on. The listener
   is already running and uploads the access loader in the preloader window.
   The loader's fastboot is asked for its serial, which names it for the two
   writes that follow, its product, the size of every partition and its
   `max-download-size`; the run stops where any differs from the surveyed
   one.
2. TWRP goes to slot B's boot image and `misc` selects slot B with the
   recovery's trigger. You power-cycle the Echo when asked, and firebreak
   waits up to three minutes for TWRP's adb.
3. Slot A's system, boot image and bootloader, and `misc`, are backed up to
   this computer, in `<data>/firebreak-backups/laser-<serial>`, where `<data>`
   is `~/.local/share` on Linux. A later run of the same Echo reuses it.
4. firebreak reads the stock system image out of the OTA, on this computer.
   Laser's is an ext4 filesystem, so the files that root it are written back
   into that image where they belong: nothing moves but what changes, and the
   image keeps its size. The one file firebreak does not make itself is the
   SELinux policy: TWRP patches that with `magiskpolicy`, in its own memory,
   and hands it back. The image is then streamed to slot A over adb, since it
   is too large for the Echo to hold a copy, read back and compared, and the
   Echo's own kernel mounts it read-only and reads the changed files back.
5. Slot A gets the stock boot image and the rooted bootloader, each read back
   and compared, and the bootloader selects slot A. The rooted bootloader is
   stock's with one gate off: stock mounts its system with `verify`, against
   a hash tree the rooted image does not have. Then firebreak waits for the
   new system's adb, for up to 10 minutes.

> [!NOTE]
> TWRP has no screen, and says on its light ring that it is up: once its
> adb is ready, the ring fills in orange, one LED after another, and stays
> lit, as a Brownie's does. That is [the recovery's ring
> script](#the-light-ring), which the recovery's tree builds into its
> ramdisk; it lit the ring on the one Laser to run it, on 2026-12-17, and
> no second Laser has. TWRP is on USB as `18d1:d001`,
> `Laser-TWRP`, and nothing is written to slot A while firebreak waits for
> it.

Every write is read back and compared, and the loader is never sent `reboot`
after a write: from a RAM loader it hangs, and the watchdog reset that follows
is no way to start a first boot. The run asks for the power to be cut and
connected again instead. `--force` skips the questions. With another adb
device plugged in too, name this Echo with `ANDROID_SERIAL`.

Before the first write from TWRP, in `stock` as in `unlock`, firebreak sends
1 KiB through adb's stdin and reads it back. A Windows adb that reads its
stdin as text cuts an image at its first 0x1a byte, and where the probe
comes back cut, every image goes to the Echo as a file, in 64 MiB pieces,
instead of through its stdin, and takes a little longer. Where adb carries
nothing at all, the run stops there, with nothing written, and says to look
at `adb devices`.

Where the access loader is already in the Echo's RAM and in fastboot, as
`--check` leaves it, firebreak asks it the same questions and goes straight
to the two writes. An Echo in fastboot under another name, as its stock
fastboot is, is never written through: it gets the upload instead.

The unlock needs no USB serial. `--serial` names the Echo's loader to
`--check`, `--select-a` and `--select-b`, for when other devices are on USB.

Rooted Fire OS has a root adb shell over USB that takes this computer's adb
key alone: the image carries it as `/adb_keys`, so firebreak reads
`~/.android/adbkey` before anything is written, and starts adb once to make
one where there is none. `unlock --device laser --insecure-adb` leaves the
root shell open to any computer, with no key. Either way its network listener
stays off. SELinux stays enforcing, with only the root `su` domain and the
shell permissive. The system starts no updater service and blocks Amazon's
update hosts.

## The light ring

The Echo has no screen, so TWRP says on its light ring that it is up. The
ring is twenty-four RGB LEDs behind two LP5036, at `0x30` and at `0x31` on
the first I2C bus, and the kernel gives each a directory under
`/sys/class/leds`, `lp5036:ledmod_0` to `lp5036:ledmod_23`, with `red`,
`green` and `blue`, a `brightness` over all three, and a `trigger`. The
device tree names `boot-anim` as the trigger of each, so a recovery with
no script for the ring shows the kernel's animation for as long as it
runs. That was read on a rooted Echo on 2026-12-17.

The recovery's ramdisk carries the script itself, as
`/sbin/laser-leds.sh`: Laser's TWRP tree builds it in, and its own init
file, `init.recovery.mt8512.rc`, starts it once adbd is ready. firebreak
packs no script for the ring, and leaves that file as the tree built it.
The script is Brownie's, [as the Brownie guide describes
it](brownie.md#the-light-ring), with twenty-four LEDs where that has
twelve: it turns each trigger to `none`, sets the colour and fills the
ring one LED at a time, in TWRP's orange, and leaves it lit. Run by hand,
it takes a look as its first word, `fill`, `breathe`, `pulse`, `chase` or
`off`, and a colour as `red,green,blue` as its second:

```sh
adb shell "sh /sbin/laser-leds.sh chase 0,200,255 >/dev/null 2>&1 &"
```

The script lights the LEDs in the order of their numbers. Whether that is
the order round the ring was not reported. The script has run on one Laser,
on 2026-12-17: in the second run below the ring lit, by the tester's
account, which is the device init file imported and its service started.
The first run took the tree's build of the day before, without the script,
where the kernel's animation went on turning.

## A port on top: layers

What the command above installs is Amazon's own Fire OS with root, nothing
of any other project in it. A port for the Echo can go on in the same run,
as a **layer**: a ZIP with a manifest, `overlay.json`, that says what goes
into the image and how. [Echo Dot Assist][eda] ships one beside its update
bundle, made from that same bundle:

```sh
uv run firebreak unlock --device laser --overlay hassmic-laser-overlay.zip
```

[The Cannoli guide](cannoli.md#a-port-on-top-layers) has what a layer is and
how it is checked. For a Laser two things differ:

- A layer may name 8349 alone, the one build firebreak lists: a layer made
  for another Echo on 8349 names a build Laser has too, and firebreak takes
  it. One made for another build stops the run, with nothing written.
- A layer's files go into the stock image in place, where it has room. The
  stock 8349 image leaves 173,160 blocks of 4 KiB free, about 670 MiB, and
  Echo Dot Assist's layer takes 3,534 of them, about 14 MiB. firebreak
  stops before TWRP writes anything where a layer needs more.

A layer has run on three Lasers: [the fourth run
below](#what-has-run-on-a-laser) says what it showed on the first, on
2026-12-17, and the fourth and fifth Lasers took one by their testers'
accounts.

[eda]: https://github.com/Gamer92000/echo-dot-assist

## Which build gets rooted

`firebreak builds` lists one build for a Laser, **8349**.
`unlock --device laser` roots an Echo on 8349 on 8349. In TWRP, firebreak
tells which build slot A holds by hashing its boot image against 8349's.
Then:

- **8349**: rooted on 8349, from an image made of its own OTA, and its own
  stock boot image goes back on. That has run on three Lasers, the second
  and third by their testers' accounts, and `stock` on both of those. No
  build is marked verified, so it is still asked about, and `--force`
  answers for it.
- **Any other boot image**: firebreak stops, and nothing is written to
  slot A. That includes one a stopped run left half-written in `boot_a`,
  which an eMMC partition cannot tell from another build's. TWRP is in slot
  B; [Restore stock](#restore-stock) puts 8349 on both slots, and another
  unlock roots it. No other build is rooted where it stands. That has run
  on one Laser, on 2026-12-17, by its tester's account: [the fourth
  Laser](#what-has-run-on-a-laser). The message names `boot_a` and the
  SHA-256 it read over each length.

One Laser on its factory build, `4195032452`, with `U-Boot
2019.04-g0150e6c9da`, refused the 8349 `access.img` in the preloader window
with `ff f3`, on 2026-12-05, and nothing was written: its preloader takes no
loader firebreak makes, so no route of firebreak's can start there. Updated
to build 8888, with `U-Boot 2019.04-g0a0a16d`, the same unit took the loader
and then the whole slot B install of the day's 8349 bundle. The reporter read
8888's `lk`, `uboot`, `tee1` and `tee2` as 8349's; that is not checked here.
Not every Laser on its factory build refuses it: another, on NS6562 with
`U-Boot 2019.04-ge8d5a70`, took the loader, by its tester's account, and
[the fifth Laser](#what-has-run-on-a-laser) says what followed.

`unlock` on an Echo in rooted Fire OS roots it again, through the preloader's
loader and TWRP, where layers are given or its adb is not what the run asks
for: locked where the run was given `--insecure-adb`, or open where it was
not. Otherwise the run says the Echo is rooted and writes nothing.

## If a run stops

Run the same command again, with the same layer if you gave one. firebreak
looks at what the Echo is doing and carries on from there: a loader left in
the Echo's RAM is used, an existing backup is kept, and slot B is written
again rather than assumed to hold TWRP. If rooted Fire OS does not start and
nothing shows on USB, run the same command too: it starts the Echo in the
preloader's loader and puts TWRP back.

### If TWRP does not answer

After the Echo is power-cycled with TWRP in slot B, firebreak waits up to
three minutes for TWRP's adb. When it gives up, it says which case this
computer sees:

- **The Echo is on USB as `18d1:d001`, and adb does not see it.** TWRP is
  running, and firebreak says so during the wait as well. TWRP takes adb from
  any computer, so another computer finishes the install too. Leave the Echo
  as it is and run the same command again: it carries on from TWRP.
- **The Echo is on USB as `18d1:d001`, and adb answers, but not as the TWRP
  firebreak wrote.** The message says what adb answered.
- **The Echo is on USB as something else, `1949:02c0` for one.** That is a
  fastboot: the loader left in the RAM, which a power-cycle ends, or
  Amazon's own. The recovery did not start.
- **Nothing from the Echo is on USB.** The recovery did not start, or it
  started without its USB: check the USB cable and try another USB port.

In the last three cases nothing has been written to slot A. Run the same
command again, which goes through the preloader's window and writes TWRP to
slot B again. If it fails the same way, the Echo boots stock as soon as
`--select-a` selects slot A, and [the troubleshooting
guide](troubleshooting.md#an-echo-dot-5th-or-4th-generation-whose-twrp-does-not-answer)
has more. The wait has run on three Lasers, and TWRP answered each time:
none of these cases has.

Do not use TWRP's generic wipe, format, or ZIP installation on this Echo.
Those operations have not been validated for Laser's eMMC layout.

Nor write an image into a partition by hand with `adb exec-in`, as `adb
exec-in 'dd of=/dev/block/…' < image` does. On one Laser `system_b` failed
its check that way three times out of three, each time with the same wrong
SHA-256, where the route's own write, `adb shell` with `dd` and a marker of
its own, `FIREBREAK-DD`, verified on the first try: 1 GB in 44 s. `exec-in`
returns before the Echo has finished and reports no status, as [what adb
shell carries](unlocking.md#what-adb-shell-carries) says.

## Laser's own options

```sh
uv run firebreak unlock --device laser --check
```

This runs everything up to the writes: the download, the upload, the loader's
identity and partition sizes, and a rehearsal of the rescue move with nothing
written. The loader is sent `reboot`, which hangs until the watchdog resets
the Echo about 30 s on, and the preloader window after that reset is caught
and given the loader again. Where it is not caught, the run stops and says
the move is not shown on this Echo. `--check` leaves the loader in fastboot,
which a power-cycle ends. It ran on one Laser on 2026-11-26, by the route
this one replaces, with the same loader.

`--select-a` and `--select-b` write only the `misc` block that selects that
slot, and nothing else. `--select-b` boots the TWRP in slot B;
`--select-a` boots rooted Fire OS after an unlock, stock on a stock Echo, and
is the way back into an Echo whose other slot does not boot. Each needs no
working system, only a preloader window, and catches the next one, for up to
two minutes. Each asks before it writes.

```sh
uv run firebreak unlock --device laser --select-a
```

Disconnect the power, press Enter, power the Echo on, and power-cycle it
again when the block is written. With `--check` added, the command loads the
loader and stops, to show that a window can be caught, with nothing written.
With other devices on USB, `--serial SERIAL` names the loader to all three of
these options, which are Laser's alone: with another device on the command
line, firebreak stops.

## Restore stock

```sh
uv run firebreak stock --device laser
```

This puts the stock 8349 system, boot image and U-Boot back on both slots
from the OTA, each read back and compared, and selects slot A. It works from
TWRP; from rooted Fire OS, and from an Echo that shows nothing on USB, it
goes through the preloader's loader and TWRP first. TWRP goes with it, since
slot B's boot image is stock again: afterwards the Echo is Amazon's own on
both slots, and the only way back in is the preloader's USB window. `stock`
has run on two Lasers by their testers' accounts, the first on 2026-12-17
with a missing default added by hand: [What has run on a
Laser](#what-has-run-on-a-laser) says what each showed. Userdata is not
touched, so a port that went on as a layer loses its files in the system
image and keeps its data under `/data`. The backup is not needed for it.

Nothing in this repository writes the preloader, `lk`, `tee1`, `tee2`,
`recovery`, `persist` or `idme`. The LK that burns anti-rollback eFuses on
loader updates is never touched: a U-Boot written to its partition is not a
loader update.

## The boot-control block

The LK reads its slot decision from the end of `misc`'s first 0x368 bytes:
a magic `0x42424100`, an init byte, and one flags byte per slot. The
priority is the **inverted** low nibble (0xE is selected, 0xF is not), the
tries are bits 4 to 6, and bit 7 marks a slot successful. The route writes
the block with the selected slot's nibble, three tries, and both slots
marked successful, as the first rooted laser booted from, on a cold start
and again after a reboot (2026-11-26). Into slot B it puts the recovery's
trigger as well, the bytes `boot-recovery` at the block's start; into slot A
nothing.

Fastboot reports `misc` as 0x80000 bytes, while the kernel's partition
table gives `mmcblk0p8` 1024 bytes. Over fastboot the route writes 0x80000,
as fastboot expects, and from TWRP the 1024 bytes the kernel gives; the
block sits in the first 0x368 bytes either way.

## What has run on a Laser

**This route, on the first Laser, on 2026-12-17**: `unlock --device laser`
from end to end, on 8349, with the tree's recovery archive of 2026-12-16
and the daemon and the tool. It was the Echo the bundle route had rooted on
2026-11-26, so slot B held that route's rooted bootloader, rooted system and
stock boot image, and slot A was stock. What the run showed:

- The access loader was already in the Echo's RAM and in fastboot when the
  run began, so no upload was made in it. firebreak took the loader for what
  it was, wrote TWRP to slot B's boot image and `misc` for slot B with the
  recovery's trigger, each in under a second, and asked for the power to be
  cut and connected again.
- TWRP came up from slot B's boot image, by `misc`'s trigger, and answered
  adb inside the three-minute wait. On this Echo it was the **bundle's
  rooted bootloader** in `uboot_b` that started it, which is stock's with
  one gate off: the stock U-Boot's own recovery path started no TWRP on
  this Echo.
- Slot A's `system_a`, `boot_a` and `uboot_a`, and `misc`, were backed up to
  the computer, the 1 GB system image in about two minutes, each read back
  against its hash.
- TWRP ran `magiskpolicy` on the stock policy with firebreak's rule set, and
  dropped no rule. firebreak built the rooted image on the computer:
  1,048,576,000 bytes.
- The rooted system went to slot A from TWRP in 77 s, and the Echo's own
  kernel read it back through a read-only mount. The stock boot image and
  the rooted bootloader went onto `boot_a` and `uboot_a`, each read back and
  compared, and `misc` selected slot A.
- Rooted Fire OS came up, Fire OS 6.5.7.5 (NS6575/8349), with root adb that
  takes this computer's key alone: the first Laser to run the releases' adb
  daemon, and the first with a keyed adb.

**A second run, on the same Laser, on 2026-12-17**, with the tree's
recovery archive of that day, the first with the ring script in it. What it
showed before firebreak stopped it at the backup:

- The access loader went in through the preloader's USB window, the first
  time by this code on a Laser. The Echo was off; firebreak listened for
  the window, uploaded the loader as the Echo was powered on, and the
  loader's `identify` gave the serial, product and partition geometry of
  the survey.
- TWRP went to slot B's boot image and started on the power-cycle, as in
  the first run by the bundle's rooted bootloader in `uboot_b`. It
  answered adb inside the wait, and its ring lit, by the tester's account:
  the device init file imported, and the ring's service started.
- The run stopped at the backup. This computer's backup of the first run
  was labelled with the recovery it was made under, and was refused under
  another, with `Resume requires the same image bundle`. That is fixed: a
  backup follows the unlock now, not the recovery release. Nothing was
  written to slot A.

**A third run, from that TWRP, on 2026-12-17**, after the fix: by the
tester's account, `unlock --device laser` found the Echo in TWRP, went on
from the first run's backup, built the rooted image, wrote slot A from the
recovery of 2026-12-17, and the Echo came up in rooted Fire OS. Its
output was not kept, so the run is recorded as it was reported and no
further.

**A fourth run, on the same Laser, on 2026-12-17**, with a layer:
`unlock --device laser --overlay hassmic-laser-overlay.zip`, Echo Dot
Assist's, begun in the rooted Fire OS the third run had left. The run said
it roots the Echo again with the layer given, and:

- The access loader went in through the preloader's USB window, and TWRP
  was written to slot B's boot image again rather than assumed, in a
  second; the Echo was power-cycled into TWRP.
- The first run's backup was validated and gone on from, in two seconds:
  the first run whose output shows the backup rule above at work.
- TWRP ran `magiskpolicy` with firebreak's rule set and then with the
  layer's four steps, two rule files with a mirror script's rules after
  each, and dropped no rule: the first time a layer's policy steps ran on
  a Laser.
- firebreak built the rooted image with the layer's 83 files on the
  computer, 1,048,576,000 bytes. It went to slot A from TWRP in 83 s,
  where the image without a layer took 77 s, and was read back and
  compared, the layer's files with the rest. The stock boot image, the
  rooted bootloader and slot A's block followed as before. The whole run
  took two and a half minutes.
- Rooted Fire OS came up, 8349, with root adb locked to this computer's
  key. Read on it afterwards: the image holds the layer's files,
  `/system/hassmic` with 82 of them, and `/init.hassmic.rc`, which
  `init.rc` imports.
- The Echo was then restarted from rooted Fire OS with `adb reboot`, and
  answered adb again 65 s later: the first restart of a rooted system on
  a Laser.

**A fifth run, on that Laser, on 2026-12-18**, with the tree's recovery of
that day, whose fstab names the partitions a Laser gives, and with no
layer. It went past the question before slot A is written, and what
follows was read on the Echo and on the computer afterwards, not in the
run's own output:

- The run said it roots the Echo again and replaced slot A's system, so
  the layer of the fourth run is gone from the image; its data stays
  under `/data`.
- The image firebreak made for `boot_b`, from the recovery archive of
  2026-12-18 taken from the computer's cache, is in the partition, byte
  for byte over its 12091392 bytes. TWRP started, answered adb inside the
  wait, and the route went on from the first run's backup to rooted Fire
  OS.
- TWRP's own log, which it copies gzipped to `/cache/recovery/log.gz` in
  its fourth second, says `AB_OTA_UPDATER := true`,
  `ro.boot.slot_suffix=_b` and `Setting active slot B`, and lists
  `/system_root` on `system_b`, 952 MB, data on `userdata`, 4966 MB,
  cache, 27 MB, and persist, 11 MB, each mounted with its size read. The
  recovery of 2026-12-17 showed 0 MB for all four, as
  [the tree's issue #1](https://github.com/Gamer92000/twrp_device_amazon_laser/issues/1)
  reported. The route uses none of that: it mounts and writes by its own
  commands.
- On the rooted system's first boot the ring stood in a dim teal, and
  Fire OS's `uxeventd` failed about every twenty seconds, `AIPC can't
  Connect to Led Controller`, and was started again. A reboot from rooted
  Fire OS cleared it. No earlier run looked at the ring in the rooted
  system, so whether they left the same is not known.

**Not yet**: `--check`; `--select-a` and `--select-b`; any build but 8349;
and TWRP's own commands on the partitions its fstab now mounts, a mount on
request, a backup or a wipe. `stock` has run on two Lasers, the fourth and
the fifth below, by their testers' accounts, and the route on a Laser
never rooted before, on the fifth.

That Echo is left with rooted Fire OS in slot A and TWRP in slot B's boot
image. Its `uboot_b` and `system_b` still hold what the bundle route wrote
there; [Restore stock](#restore-stock) puts stock back on both.

**On a fourth Laser, on 2026-12-17**, reported by Toadvlr, from `b1bbf09` on
Linux with the `check` default added by hand: without it `stock --device
laser` stopped before any partition was written, which is fixed. The Alexa
app said the Echo was on 8349. Three runs, as they were reported:

- The first `unlock` wrote TWRP to slot B and stopped there: `boot_a` holds
  a build no survey has read, so nothing was written to slot A. The
  tester's own read-only checks agreed with the refusal. The partition
  labels and sizes were valid, the recovery's hashes of the checked boot
  range matched the host's, and neither that boot image nor `system_a`
  matched any fingerprint they surveyed, while `system_b` matched the 8349
  manifest exactly. What slot A held is not yet known. `boot_b` had been
  replaced by TWRP by then, so which slot had been active could not be
  told.
- `stock --device laser`, from that TWRP, after the tester had backed up
  `system`, `boot` and U-Boot on both slots and `misc`: all eight stages in
  about 3 minutes 2 seconds, every partition written and the slot selection
  read back. Its last line said the Echo waited in fastboot. It did not: a
  cold boot brought up stock, the animation ended and the mute button
  answered. That line is fixed.
- `unlock --device laser` again, with Echo Dot Assist's layer,
  `2026.12.17.022729`: all ten stages in about 5 minutes 44 seconds, the
  writes verified, and rooted Fire OS came up with root adb. The tester
  read the port running and its self-test passed, its ESPHome and web
  interfaces up, Amazon's updater services stopped and Bluetooth
  provisioning begun. Wi-Fi adoption, voice requests and everyday use were
  not tried. No check was bypassed, by the tester's account.

By the sequence reported, it was the **stock U-Boot** that started the TWRP
of the third run: `stock` had written stock's U-Boot to both slots and read
it back, the Echo cold-booted into stock, and the next run's TWRP came up.
The tester does not say which bootloader started it, so that is recorded as
following from the report. Whether the Echo had been rooted before, which
would make the first run's TWRP the stock U-Boot's as well, is asked and
not yet answered, as is what `boot_a` held; so is a TWRP fstab mapping
issue the tester mentions.

**On a fifth Laser, reported on 2026-12-18**, by imalleyesandears, from
`26a9024` on Debian: a unit its tester reports as never rooted, on NS6562
(`5151N`) in slot A and `5157N` in slot B, with `U-Boot 2019.04-ge8d5a70`.
Before anything was written the tester read from TWRP, and kept, both
slots' system and bootloader, `boot_a`, `tee1`, `tee2` and `misc`, each
checked against a SHA-256 the Echo gave. Three steps, as they were reported:

- By hand, before either command, 8349's system, boot image and U-Boot,
  taken from the OTA with firebreak's `extract`, and `misc` for slot B
  went to slot B alone, with slot A, the TEE and the LK untouched. On a
  power cycle the Echo came up in stock 8349: **stock 8349 starts on a TEE
  that is not what the six builds ship**. Both `tee1` and `tee2` hash to
  `7be63c20` over their first 512,000 bytes, as the tester gives the first
  eight digits, where all six builds' hash to `0b065a5d`: no TEE firebreak
  has read begins so. The tester calls the unit's TEE and LK its factory
  ones, of 2024; what the LK hashed is not said.
- `stock --device laser`: 11 stages in about 15 minutes, 8349 on both
  slots, slot A selected and every write read back.
- `unlock --device laser --overlay`, with Echo Dot Assist's layer: the run
  asked about rooted 8349, built the image in 7 s, wrote it in 89 s, and
  read the boot image and the rooted bootloader back. The Echo came up in
  Fire OS 6.5.7.5 (NS6575/8349) with root adb locked to the tester's
  computer and the port on `:28931` and `:26053`, and has been in daily use
  since, by the tester's account.

The tester writes that on this unit the preloader took the 8349 access
loader and the stock U-Boot started firebreak's TWRP from `boot_b`. So of
the two Lasers reported on their factory builds it is the second, and the
first to take the loader; and it is the first never rooted before to run
either command. The day is not said, only that the runs were made from
`26a9024`, of 2026-12-17. What the tester saw of `exec-in` in TWRP is
[above](#if-a-run-stops).

**On a sixth Laser, reported on 2026-12-18**, by its tester, from PowerShell
on Windows: the first of this route on Windows. As the screenshot of one
run and the tester's messages give it:

- `unlock --device laser` wrote TWRP to slot B and selected it, the Echo came
  up in TWRP, and the run stopped at `boot_a`: a build firebreak does not
  know, as on the fourth Laser. Nothing was written to slot A. By the
  tester's account, adb then listed TWRP on that computer by turns as
  `recovery` and as `offline` with no serial; in the second case firebreak
  saw no Echo and went through the preloader, where one window did not take
  the loader.
- A later `stock --device laser`, begun with TWRP not listed, caught the
  preloader's window: the loader answered `identify`, TWRP went to slot B
  again, the Echo restarted into TWRP and its adb answered inside the wait,
  47 s in all. Its first write, `write stock 8349 to slot A`, stopped after
  40 s with `Readback mismatch: system_a`, and nothing else was written. The
  1 GB alone takes 77 s to 89 s to go over on Linux, so the stream had not
  carried the image. The tester measured why afterwards, by hand: on adb
  37.0.3, `adb shell` and `adb shell -T` both stop at the first 0x1a the
  Echo is sent, and `adb exec-in` brings nothing back. So no newer adb
  carries a stream from Windows, where `adb shell` never sets its stdin to
  binary, as [What adb shell carries](unlocking.md#what-adb-shell-carries)
  says. `misc` is the seventh write, so
  the Echo kept coming up in TWRP. Since then both stages from TWRP probe adb
  first, and where it cuts, write in pieces pushed as files.
- With the probe and the pieces, reported by its tester on 2026-12-19, in
  TWRP: the probe found the cut, and the run said so. `/tmp` had the room,
  the first piece went over by push and read back as the same sha256 on the
  Echo, and `dd` refused `conv=notrunc` with `dd: conv option disabled`,
  writing nothing. So none is given now. No piece has been written on an
  Echo yet.

**Before it, on one unit on build 8349, on 2026-11-26**, by the route this
one replaces, which wrote slot B from a bundle laser-os-builder made:

- A sealed loader goes through the preloader window: 8 uploads of 8. One
  edited after sealing is refused after a correct checksum: 3 of 3.
- A RAM-loaded loader only sits in fastboot. Three images reset at 31.7,
  31.8 and 31.8 s after an attempt to boot.
- The route's own `--check`, a second run that day: the listener caught the
  window and the access loader went through it. The loader answered fastboot
  with the serial, `product laser`, the surveyed partition sizes and
  `max-download-size`. `fastboot devices` lists it as `Android Fastboot`,
  not `fastboot`. The rehearsal sent `reboot`, the watchdog reset the Echo,
  and the window after that was caught and given the loader again.
- The route itself ran end to end later that day, with the Echo Dot Assist
  port baked into the system, and its checks of the booted Echo passed.
- Slot B got the stock `boot_b`, the rooted bootloader in `uboot_b`, the
  rooted `system_b` as ten sparse pieces, about 308 MB of downloads for the
  1 GB image, and `misc`. It booted from a cold start and again after
  `adb reboot`. Root USB adb came up by itself, about 29 s after the reboot.
- The stock unit's `recovery` partition is 16 MiB of zeros.

**On a second Laser, on 2026-12-05**: the unit
[above](#which-build-gets-rooted), which refused the loader on its factory
build and took the slot B install once updated to 8888.

**And on a third, on 2026-12-15**, reported by Jonas Wolf: the bundle built
in WSL2 and flashed from native Windows 11, with the day's flash fix applied
by hand, fastboot reading a file only once firebreak has closed it, which
this route has built in. The unit took the 8349 loader and the whole slot B
install, and came up with keyless root adb, SELinux enforcing, and slot A
untouched. `--select-a` was not tried on it.

So each piece of the route has now run on one Laser at least: `unlock` and
a layer on three, `stock` on two. What the runs on the first Laser cannot
vouch for:

- TWRP started by the **stock** U-Boot's recovery path. On that Laser the
  rooted bootloader of the bundle route did the starting, from the same
  code with one gate off. The path was read in the stock U-Boot's
  disassembly on 2026-12-16. On the fourth Laser, by the sequence its
  tester reported, the stock U-Boot started the TWRP of the run after
  `stock`; whether it started the first run's depends on what `uboot_b`
  held, which is not yet known. On the fifth, by its tester's account, the
  stock U-Boot started firebreak's TWRP on a unit never rooted before.

Read on a computer, on 2026-12-16 and on 2026-12-17, with firebreak's own
readers:

- **The 8349 OTA**, downloaded by firebreak itself: its boot, system and
  U-Boot images, each hashed to its pin. All six builds ftvdb lists for
  Laser ship one U-Boot.
- **The recovery path** of that U-Boot: what starts it, which image it reads
  and how much of it, which configuration it starts, and that nothing clears
  the trigger.
- **The stock system image**: an ext4 filesystem of 1,032,179,712 bytes in
  the 1,048,576,000-byte partition, read whole, every file's bytes, mode,
  owner and label equal to what `debugfs` reads.
- **The two loaders**, made by firebreak from the OTA's U-Boot with the
  builder's own patches: each comes out byte for byte as the one that ran on
  2026-11-26.
- **The TWRP image**, built on 2026-12-17 from the tree's build of that
  day: Laser's tree's ramdisk, with its ring script in it, packed by
  firebreak over the stock boot FIT, gives a 12,087,296-byte image whose
  twenty signed streams equal stock's and whose default configuration is
  the recovery's, with 495,616 bytes to spare; the tree's own packer gives
  an image of the same size. Built as Cannoli's tree has it, the ramdisk
  was too large to pack.
- **The stock kernel**: its embedded configuration has every initramfs
  decompressor, lzma included, and it is Brownie's kernel in all but 78
  bytes of 17,510,400.
- **The three archives**, taken by firebreak's own code from the cache as a
  run takes them: the recovery is the tree's build of 2026-12-17,
  `f3fbb360…`, from which firebreak's code packed the TWRP image above,
  with the ring's script and the init file that starts it as the tree
  built them; the daemon is `8c38b2eb…`, the one Cannoli's, Brownie's
  and Cheesecake's releases hold, rebuilt from the same sources in Laser's
  tree; the policy tool is `e5fafc1f…`, the same tool.
- **The rooted image**, made from the stock one with the edits the bundle's
  had: it reads back as its own tree, and against the bundle's image its
  3,386 entries are equal in every file but the adb daemon, and in every
  mode, owner and label but `init.firebreak.rc`'s, which takes `init.rc`'s
  as on a Cannoli. The files it changes keep stock's timestamps where the
  bundle's carry the day's. `e2fsck` finds nothing in it that it does not
  find in stock's.
- **The rooted image with a layer**: echo-dot-assist's own packer packs its
  Laser bundle as `hassmic-laser-overlay.zip`, 83 files for 8349, since its
  `device.conf` asks for a layer, and firebreak runs the image build on it
  with the policy tool run on this computer under an emulator in place of
  the Echo. Every file lands with its bytes, mode and label as the layer
  says, the four policy steps drop no rule, and `e2fsck` is no less clean
  than on stock. The policy holds every rule the bundle's image with the
  port had, and three newer ones, and 694,923,264 bytes stay free. Against
  that image 3,382 entries are equal; the port's directory is labelled as
  `system/bin` is, where the bundle's carries no label.
- **The light ring**, read on the rooted Echo on 2026-12-17: twenty-four
  LEDs, `lp5036:ledmod_0` to `lp5036:ledmod_23`, twelve on an LP5036 at
  `0x30` and twelve on one at `0x31`, each with the device tree's
  `boot-anim` trigger. Against the tree's ramdisk of 2026-12-16, the one
  that ran, that of 2026-12-17 adds the ring's script and changes the init
  file that starts it; in all else the two differ in their build stamps
  and in files the build gives other bytes on every run.

Until each of the runs above has run, treat a first run of it as a test.
