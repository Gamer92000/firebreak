# Root an Echo Dot (4th Generation)

Use this guide for **Brownie, NS6575/build 8349**. `stock` puts back any of
the six builds firebreak lists, and `unlock` roots an Echo on the build it
holds, 8888 included, as [Other builds](#other-builds) says. firebreak
declares the
same route for it as for the Echo Dot (5th Generation),
`unlock --device brownie`: rooted stock Fire OS in slot A, headless TWRP in
slot B, userdata kept. Hold Volume Up from before the power goes on until
TWRP answers to enter the recovery afterwards. There is nothing to build:
firebreak downloads the few pieces it needs, each pinned by hash, and makes
the rooted system image itself, on this computer. Run it from a checkout of
this repository, as `uv run firebreak`: the firebreak on PyPI has no
Brownie.

> [!IMPORTANT]
> Community supported. This Echo's route is kept by its author,
> Gamer92000, not by firebreak's maintainer, who has not tested it. It
> needs a soldered USB connection, and one of the pads carries 12 V: read
> [Connect USB](#connect-usb) first. Its rooted Fire OS takes adb from this
> computer's key alone, unless `--insecure-adb` opens it to any computer;
> its TWRP takes adb from any computer. [What has run on an
> Echo](#what-has-run-on-an-echo) is listed at the end: the whole route
> and `stock` have run on one Echo, the recovery's download has not.

Brownie stores its firmware in NAND UBI volumes and has no published amonet
unlock, so it takes the route written for Cannoli, a device plugin declared
like the others. [The implementation notes](unlocking.md#brownie) say where
the two differ. Every number in this guide was read from Amazon's own 8349
OTA or off the Echo, not carried over from Cannoli's.

## What was read from the 8349 OTA

The OTA is Amazon's own, from its CDN as every OTA here is
([FTVDB's record][firmware]):
`update-kindle-brownie_mt8512_nand-NS6575_user_8349_0013323246980.bin`,
128681684 bytes, SHA-256
`8e928cc7f1897642e2031078fd2ddb02d32b4799f6eb88a58d539360dacd59f5`.
Its payload was read with firebreak's own reader, and every image matched
its manifest and [the partition table](devices.md#brownie).

| Read | What it says |
| --- | --- |
| Volumes | `uboot_a`, `uboot_b`, `tee1`, `tee2`, `idme_nand`, `persist`, `misc`, `boot_a`, `boot_b`, `system_a`, `system_b`, `cache`, `userdata`, as `ubi0_0` to `ubi0_12`: Cannoli's layout without `mcupm` and `scp` |
| `boot` | 11161600 bytes; a FIT of a 32-bit ARM kernel, Linux 4.9.77, at `0x40008000`; a device tree for each board revision, fourteen in all; and a ramdisk of 3757896 bytes that the FIT labels `gzip` |
| `system` | 124944384 bytes, SquashFS |
| `uboot` | 970752 bytes; a signed FIT whose payload is 968264 bytes, SHA-256 `7681a3b9dbefc53216933df855c200e863e834cab72e7eee601268b145a08baa` |
| The bootloader | four `brhgptlk` copies of 237568 bytes, byte-identical, holding LK and a key store |
| The root edits | all seven files the route rewrites are where Cannoli has them, with the same lines; only the fstab is named `fstab.mt8512` |
| Fire OS | 7.1.2, `armeabi-v7a`, model `AEOBN`, `ro.product.device` `brownie` |

All six builds ftvdb lists, 6562 to 8888, were read the same way on
2026-12-13, each of the twelve partitions whole, and each is as the
partition table says. They ship one bootloader, one U-Boot and one TEE, so
the route has no firmware floor to bring an Echo up to: its
plan has no `Upgrade` step and writes no bootloader. The Echo this was all
run on came on Fire OS 6 8149, and its slot A held that build's boot and
system images and the one U-Boot; it started the 8349 kernel in TWRP. Its
TEE volumes were not read.

[firmware]: https://ftvdb.com/echo/firmware/com.amazon.brownie.android.os/799f78eebae48b3002cc92299861a88d-13323246980-fire-os-6-5-7-5-ns6575-8349-2026-10-27/

## What the Echo showed

All of this was run on one Echo Dot (4th Generation), on Fire OS 6 8149. Its
bootloader was reached through the pads under its rubber foot,
[as below](#connect-usb), and first of all firebreak's own listener caught
the window, uploaded the `access` image it makes, the bootloader started it,
and its fastboot answered `product brownie` and gave a serial. That was the
first time any of the route ran through firebreak. It then started the
route's `select-a` and `select-b` images the same way, and each answered
`brownie-bcb-1`: stock U-Boot's own `bcb write` had taken the slot values.
Last it started a probe, the first recovery loader's patches with a hook that
reports three of stock U-Boot's variables: `loadcfg` was the recovery
configuration.

| Read off the Echo | What it says |
| --- | --- |
| The board | PVT: its device tree names `amzn,brownie-mt8512-nand-dvt` and `-pvt` and `Amazon Brownie DVT/PVT`, which is `fdt-12` in the stock boot image, the tree that `brownie-mt8512-nand-pvt-recovery` boots |
| The flash | NAND: `/proc/mtd` gives `ubi0`, `0x1fac0000` bytes, in erase blocks of `0x40000`, the 256 KiB the stock image's size had said |
| `boot_a`, `boot_b` | `0xc1c000` each, the 12697600 bytes stock U-Boot's own resize gives |
| `uboot_a`, `uboot_b` | `0xf8000` each |
| `system_a`, `system_b` | `0x7728000` each: the stock system image's size |
| `tee1`, `tee2`, `misc` | `0xba000`, `0xba000` and `0x3e000` |
| `idme_nand`, `cache`, `persist` | `0x3e000`, and `0x4d8000` each |
| `userdata` | `0xc27a000` |
| The bootloader's USB window | `0e8d:2000`, and not for long |
| The loader in RAM | its fastboot is `1949:02b0`, `product brownie`, `max-download-size 0x01e00000` |
| What its fastboot answers | `product`, `serialno`, `slot-count`, `current-slot`, `secure`, `version`, `version-bootloader`, `version-baseband`, the two download sizes, and `partition-size:` for a volume. `getvar all`, and every other name, is `Variable not implemented`, so the route reads `partition-size:` alone |
| `version-bootloader`, `secure`, `slot-count`, `version` | `U-Boot 2019.04-g0a0a16d`; `yes`, which opening the fastboot does not touch; `2`; and `0.4` |
| `misc` | the slot with the higher priority nibble boots: `0x365` is slot A and `0x366` slot B, with the magic `0x42424100` at `0x360`; stock's two values are `0x8f` and `0x8e` |
| `getvar current-slot` | always `_a` from the loader in RAM, whatever `misc` holds, as its handler returns a fixed string |
| Rooted Fire OS | its adb is `1949:02b8` |
| Fire OS as it came | 8149: slot A held that build's boot and system images, each checked by the SHA-256 of what the route's backup read off it, and the one U-Boot |

`limits` and `recovery_config` in `firebreak/devices/brownie.py` and
`contrib/73-brownie.rules` hold these, and `limits` stops a run where an
Echo's volumes differ from them.

The next day the Echo was taken through the route's first stage, one
loader at a time. TWRP's image, 12324864 bytes, was flashed to `boot_b` and
the first recovery loader to `uboot_b` over fastboot; slot B was selected;
and the Echo restarted into stock, not TWRP. A probe then read the volumes
back through stock U-Boot's own `ubi read`: `boot_b` held TWRP's image and
`uboot_b` the loader, so both writes had taken and slot B was selected, with
a byte that says stock had started from it and marked it successful. The
recovery loader makes stock U-Boot boot the configuration that carries the
ramdisk, and stock's plain configuration carries none: stock started through
the other volume's U-Boot. Whether the bootloader always starts `uboot_a` or
refused what was in `uboot_b`, its image did not settle; nothing of the route
is written there now.

`recovery-b`, remade for the RAM, was started next and answered
`brownie-rec-11`, and after a restart TWRP answered adb:

| Read off the Echo, in TWRP | What it says |
| --- | --- |
| The recovery | TWRP `3.7.0_9-0`, device `brownie`, root adb with no key, SELinux permissive: `Recovery.check()` passes |
| The command line | `init=/init root=/dev/ram0 androidboot.slot_suffix=_b`: stock took its own recovery path, and reset `bootmode` to `1` |
| The kernel | Linux 4.9.77, the 8349 OTA's, started on an Echo whose own slot A was 8149 |
| USB | `18d1:d001`, the gadget `usb.rc` sets up, bound to `11211000.usb`, the mtu3 port; the Echo has no `mt_usb` device, whose mode stock's recovery ramdisk writes |
| The volumes | `/dev/ubi0_0` to `/dev/ubi0_12`, with the sizes the table above gives |
| Slot B as TWRP reads it | `boot_b` and `uboot_b` are what was written, by SHA-256 of their first 12324864 and 970752 bytes |
| The backup | six volumes read over adb in 30 s, each with the digest the Echo gave for it; `misc` holds no bootloader command, and slot B's byte is `6f`: one try fewer than the seven the loader wrote, as the bootloader counts a slot's tries down at each start |
| The policy tool and the UBI helper | Cannoli's `magiskpolicy` and `ubivol` run in this TWRP: the tool patched the stock 8349 policy in its memory, and the helper read the volumes' names and sizes |
| The rooted system image | built from the 8349 OTA in 5 s, 114307072 bytes inside the 124944384-byte volume, ten files changed; pushed to the Echo, mounted by its kernel through a loop device, and every changed file read back alike |
| Memory | 476 MB, of which `/tmp` has 232 MB free |

`/proc/idme` is there, with `bootmode` among its variables, and it is
read-only: no path into recovery is set from Linux.

The first stage then ran once more through `cannoli.stage_loader` itself,
with the images firebreak makes, so that TWRP started from the 12320768-byte
image of that build, before the light ring's script came in. From that TWRP
the second stage ran through `cannoli.stage_root`: slot A, slot B and `misc`
were backed up to the computer, the rooted system image was built and
written to `system_a` with the OTA's boot image to `boot_a` and `root-a` to
`uboot_a`, each read back and compared, `select-a` was started in the RAM,
and the Echo booted rooted Fire OS.

| Read off the Echo, in rooted Fire OS | What it says |
| --- | --- |
| Fire OS | `NS6575/8349N`, on an Echo that was on 8149: `ro.build.fingerprint` is the OTA's, and its kernel is the OTA's 4.9.77 |
| adb | root, in `u:r:su:s0`, with `ro.adb.secure` `0` and `service.adb.tcp.port` `-1`: no key, and no network listener |
| SELinux | enforcing |
| The boot | `androidboot.slot_suffix=_a` and `ro.boot.veritymode` `disabled`: the rooted bootloader's patches |
| The edits | no updater service runs, and `/system/etc/hosts` sends Amazon's update hosts to `127.0.0.1` |
| Slot A, read from the system | `system_a` is the image firebreak built, byte for byte over its 114307072 bytes; `boot_a` the OTA's boot image and `uboot_a` `root-a`, each by SHA-256; the rest of each volume is `ff` |
| Slot B, read the same way | `boot_b` is TWRP's image of that build, and `system_b` the stock 8149 image the Echo came with; `uboot_b` still holds the first recovery loader |
| `misc` | slot A at `ff` and slot B at `fe`: what `select-a` writes |

The Wi-Fi driver, a module under `/system/lib/modules`, is loaded.

## The button hook

The hook was read in loaders started in the RAM, one at a time and with
scripts outside the command. Its first form read the mute
button, pin 43, and the Echo started with it booted stock however the button
was held. Volume up is what other devices' recoveries are started with, and
the hook reads that, SoC pin 40. A probe answered its product with the key
pins' registers as the first stage had left them and what the four keys
read; its boots gave the two ways the first stage leaves them.

| Read off the Echo, in the RAM | What it says |
| --- | --- |
| The key pins in one boot | `btn-0041ff4f-e-…`: four GPIO inputs with their pulls on, as the stock kernel's device tree has them, but pin 40 switched to another function |
| The key pins in another | `btn-5000d0f0-0-0`: pins 40 and 42 outputs, the pull off and the input disabled |
| The keys, read by the probe | volume down, action and mute each read 0 while held and 1 released; volume up, on its other function, never changed |
| A boot with volume up held | the hook's own line in the trace, `[button hook: volume up is held, so 8 is answered]`, between stock's own; then slot B's image read, `brownie-mt8512-nand-pvt-recovery` chosen, kernel, ramdisk and `fdt-12` each verified and loaded, and `Starting kernel ...`, with no error in 619 lines |
| The kernel it started | does not come up: U-Boot starts the watchdog at 30000 ms and nothing kicks it, so the Echo resets about 31 s after the loader starts and boots from NAND. The console the kernel keeps across resets does not say where it stops: any boot leaves in it the two lines the kernel prints when it takes that console over, 74 bytes, rooted Fire OS and TWRP as well |
| The same loader with volume up up | rooted Fire OS after 60 s against the 28 s of a boot from NAND: the same stop and reset, then stock's own boot |
| `root-a` with the hook, written to `uboot_a` | over fastboot from the access loader in the RAM, 1015808 bytes, and read back from rooted Fire OS byte for byte |
| A boot from it, volume up up | rooted Fire OS as before, by the power key and with no watchdog: `bootreason=power_key` and `wdt_sta=0x0` |
| A boot from it, volume up held from before the power goes on | TWRP `3.7.0_9-0`, its adb up 9 s after the kernel started, with `root=/dev/ram0 rw` and mode 8's volumes on its command line and `bootreason=power_key`. `misc` as it was, slot A at `ff` and slot B at `fe` and no command in it, and IDME's `bootmode` still `1` |
| A boot from it, volume up held, with the recovery that carries the light ring's script in `boot_b` | TWRP again, and its ring filled in TWRP's orange: init started `brownie-leds` with the bind 8.6 s after the kernel, and all twelve LEDs read `[none]` at `255` in `255 127 0`. `misc` and IDME as on the boot above |
| A restart out of that TWRP, volume up up | rooted Fire OS, whose adb answered 32 s after the Echo left USB: by the power key and with no watchdog, `bootreason=power_key` and `wdt_sta=0x0`, `androidboot.slot_suffix=_a`, root adb in `u:r:su:s0`, SELinux enforcing, and the slot control as it was. Fire OS's own `ledcontroller` had the ring, each trigger on `none` |

So the hook does its part, and what does not come up is the kernel: a
loader in the RAM boots none on this Echo, hook or no hook. From the
bootloader in NAND both are read: rooted Fire OS with the button up, and
TWRP with it held. The trace was taken with a
tap on stock U-Boot's serial transmit
function, writing each character to `0x44410000`, the start of the pstore
area the stock kernel reserves, where a reset leaves it; a second loader,
started in the first stage's window after the reset, answered it over
fastboot, 48 characters to a `getvar product`.

## The recovery must be smaller

Stock U-Boot keeps both boot volumes one size. At every boot its own
`resize_boot_volume` calls U-Boot's `ubi_resize_volume` on `boot_a` and on
`boot_b` with 50, and it attaches UBI as `ubi.mtd=ubi0,4096,20,0`: 4 KiB
pages, with 8 KiB of every erase block under UBI's headers. So a boot volume
is 50 erase blocks, 253952 bytes of data in each, 12697600 in all. The stock
boot image takes 44 of them. This was read from the U-Boot's code first, and
the Echo's loader then reported `0xc1c000` for both volumes, which is the
same number; the same arithmetic gives Cannoli's 13676544-byte boot volume,
which its units report.

The recovery is the stock kernel with TWRP's ramdisk in place of Amazon's.
firebreak's own packer, on the real stock boot image, with ramdisks that
Brownie's tree built along the way, makes:

| The recovery image | bytes | erase blocks |
| --- | --- | --- |
| ramdisk built as Cannoli's is | 14307328 | 57 |
| without nano, bash, Python and MTP, by TWRP's four flags | 12812288 | 51 |
| also without `charger` and keymaster's libraries, by two patches | 12320768 | 49 |

The third is inside the volume by 376832 bytes. The first two are not, and
the packer stops on each. The first two were packed with an earlier
`usb.rc`; the third, at 12324864 bytes, with two lines since removed from
it, for a node the Echo does not have. nano, bash, Python and
MTP go by TWRP's own `TW_EXCLUDE_*` flags. `charger` comes from
build/make's base package list and keymaster's libraries from TWRP's fixed
relink list, and no product makefile can filter either, so the tree carries
a patch for each. The packer leaves out the sanitizer runtime besides. It
keeps every node of the stock FIT, whose fourteen device trees come to
724141 bytes. This route runs `sh`, toybox and its own helper in recovery,
and none of what was left out. Both the 12324864-byte image and the
12320768-byte one were written to an Echo's `boot_b` and started there. With
the script of [the light ring](#the-light-ring) in, the third row comes to
12324864 bytes again, 372736 bytes inside the volume, alike from
firebreak's packer and the tree's; that one was written to the same Echo's
`boot_b` from its TWRP and started with volume up held.

firebreak packs every recovery ramdisk with lzma and labels it `none` in the
FIT, for the kernel to unpack itself, as Cannoli's stock image labels its
own. U-Boot's `bootm` decompresses a kernel image and never a ramdisk, and
Brownie's stock kernel carries the same initramfs unpackers as Cannoli's, lzma
among them. A FIT's signatures cover its kernel and its device trees and not
its ramdisk, so the label is outside them. `BOOT_VOLUME` in
`firebreak/devices/brownie.py` is the 12697600, and the packer stops on a
recovery larger than it.

The recovery's adb is set up by `firebreak/assets/brownie/usb.rc`, which the
packer puts in the ramdisk in place of TWRP's own USB init file: a configfs
gadget with FunctionFS, bound to the port once adbd has it. It is Cannoli's
file but for the Echo's name and a second service, [the light
ring](#the-light-ring)'s. Stock's
own recovery ramdisk writes `/sys/devices/platform/mt_usb/cmode`, and the
tree's ramdisk keeps those writes in its `init.recovery.mt8512.rc`, which
the packer empties as it empties Cannoli's. The Echo needs none of them:
its kernel has no `mt_usb` device, and the first TWRP to start on one
enumerated as `18d1:d001` with the gadget bound to `11211000.usb`.

The stock image carries fourteen device trees, 724141 bytes, one for each
board revision and for boards with other storage or another SoC. The recovery
boots one configuration, `brownie-mt8512-nand-pvt-recovery`, whose tree,
`fdt-12`, is the one the Echo runs. `brownie-mt8512-nand-recovery`, which
names no revision, boots `fdt-14`, the MP tree, which has thirty nodes more
for other LED and codec chips.

## The light ring

The Echo has no screen, so TWRP says on its light ring that it is up. The
ring is twelve RGB LEDs behind an LP5036 at `0x31` on the first I2C bus, and
its kernel gives each a directory under `/sys/class/leds`,
`lp5036:ledmod_0` to `lp5036:ledmod_11`, with `red`, `green` and `blue`, a
`brightness` over all three, and a `trigger`. The device tree names
`boot-anim` as the trigger of each, and nothing in recovery took the ring
over, so the first TWRP to start on an Echo cycled through the kernel's
animation for as long as it ran.

`usb.rc` starts a second service with the bind, once adbd is ready:
`firebreak/assets/brownie/leds.sh`, which the packer adds to the ramdisk as
`/sbin/brownie-leds.sh`. It turns each trigger to `none`, sets the colour
and runs its look for as long as recovery does. With no argument it fills
the ring one LED at a time, in TWRP's orange, and leaves it lit. Run by
hand, it takes a look as its first word, `fill`, `breathe`, `pulse`,
`chase` or `off`, and a colour as `red,green,blue` as its second; the
service line in `usb.rc` is where to give them for good. Under init its
output would go to `/dev/null`, so what it has to say is in
`/tmp/brownie-leds.log`. By hand it says it on the shell instead: adbd
gives its shells `TMPDIR=/data/local/tmp`, which recovery does not have,
and where there is no directory to log in the script logs nothing. A look
run by hand is ended with `kill -9`, as the Echo's `sh` acts on a plain
`kill` only once the `sleep` it is in has ended, which for `fill` and `off`
is an hour. The policy would refuse the service's writes to `sysfs` as it
refuses the bind's to `configfs`, and recovery runs permissive.

Each look ran from adb in a TWRP's RAM, and the ring read back as the
script set it. Started as init starts the service, in `u:r:recovery:s0`
with no `TMPDIR`, it took the ring over the same way,
with an empty log; a first version had ended at its log by hand. The image
with the script in, 12324864 bytes, was then written to an Echo's `boot_b`
from the TWRP it was in, and the Echo, started with volume up held, lit the
ring by it: init started the service 8.6 s after the kernel did, and all
twelve LEDs read `[none]` at `255` in `255 127 0`. Restarted out of that
TWRP, the Echo came up in rooted Fire OS, whose own `ledcontroller` holds
each LED's `color` file open, with every trigger on `none`: the orange
does not outlive recovery.

## Deriving the patches

Brownie's loader tables were made from these measurements. The four loaders
are tables under `firebreak/assets/brownie/` that turn the OTA's own U-Boot
into each. `access` opens the fastboot of the loader in RAM, `select-a` sets
the slot through stock U-Boot's own `bcb write`, `root-a` starts a rooted
slot, and `recovery-b`, started in the RAM as the other three are, selects
slot B and asks stock U-Boot for its recovery: nothing of this route is
written to `uboot_b`.

- **`access` and `root-a` both ran on the Echo.** `access.json` patches
  the fastboot restriction check at `0x44e4491c` to return 0, and the `flash`
  command's production-lock branch at `0x44e3ed64` to branch always.
  `root-a.json` patches the verity decision at `0x44e41d54` to return 0, and
  the kernel command line's format string, at payload offset `0xb82f6`, to
  mount the slot's UBI block device as a SquashFS root. The second edit goes
  with the first: a rebuilt SquashFS image carries no verity metadata, and
  the first edit is what turns verity off for it. Firebreak's own upload
  started `access` on the Echo, and the second stage wrote `root-a` to its
  `uboot_a` and read it back alike, and the Echo booted rooted Fire OS from
  it, with `ro.boot.veritymode` `disabled`.
  Firebreak reseals `access` to an image of its own, SHA-256 `24a1320d…`,
  and that is the image its own upload started; `root-a` it pads to the
  volume's size, as it does Cannoli's.
- **The slot loaders were Cannoli's hook at Brownie's addresses, and the
  Echo started both.** Stock U-Boot enters fastboot at boot by running
  `fastboot usb 0` as a command, at payload offset `0x185d8`. `select-a` and
  `select-b` patch the command dispatcher's restriction check,
  `is_restricted` at `0x4489c`, to return 0, and plant a 68-byte hook in
  what is left of its body; the call to fastboot is pointed at the hook. The
  hook runs `bcb write 15 7 1 14 7 1` for slot A, or
  `bcb write 14 7 1 15 7 0` for slot B, through U-Boot's own `run_command`,
  keeps whether that returned 0 as the last character of `brownie-bcb-?`,
  and then runs `fastboot usb 0`. `getvar product` answers that marker, the
  `brownie-bcb-1` the plan checks. Brownie's `bcb write` was read in
  disassembly: it takes six numbers and packs each slot's priority, tries
  and successful into one byte of the BCB, as Cannoli's does, so stock's two
  values are `0x8f` and `0x8e`. The three strings live in the `bcb`
  command's long help text, which nothing points to. The builder, fed
  Cannoli's addresses instead, gives Cannoli's two shipped slot loaders byte
  for byte. `select-b`'s table is gone: its command is the first of
  `recovery-b`'s, and no step of the route starts it on its own.
- **A table does not carry over by its bytes.** Cannoli's `access` patches
  one function to return 0, and that opens its fastboot. Brownie's opens with
  two other patches; and the bytes of Cannoli's patch are the first bytes of
  Brownie's verity decision, which patched alone leaves its fastboot locked.
- **Its U-Boot is not Cannoli's, but nearly.** The two are built from the
  same sources, to judge by their strings: those Cannoli's patches live
  among are there (`mtk_boot`, the `bcb` commands, `fastboot usb 0`), and
  the longer regions Cannoli's patches overwrite were found in Brownie's
  payload byte for byte, at four fixed shifts: -11180, -12336,
  -1049 and -10039 bytes. The shorter sites matched nothing, as they hold
  addresses that moved. Each is to be found again by disassembling
  Brownie's own payload.
- **The recovery loader is started in the RAM, and stock U-Boot is asked for
  the recovery.** Cannoli's button hook, the one in
  `firebreak/assets/cannoli/uboot_buttons.S`, is in its `root-a`, not its
  `recovery-b`: it is how a rooted slot A is sent into slot B's recovery.
  Cannoli's `recovery-b` makes slot B boot the configuration that carries the
  ramdisk, at autoboot in place of the command `bootcmd` names, and where
  stock would enter fastboot. Brownie's first one made a branch of stock
  U-Boot a no-op, so that it left the `-recovery` configuration chosen, and
  was written to `uboot_b` for the bootloader to start: the Echo did not
  start it. So Brownie's `recovery-b` is a loader for the RAM, Cannoli's slot hook
  twice over, 108 bytes where the slot loaders' is 68. It runs
  `bcb write 14 7 1 15 7 0`, which selects slot B, and then
  `idme bootmode 3`, stock U-Boot's own command, which sets an IDME variable
  and writes IDME. Stock's `check_recovery_mode`, at payload offset
  `0x41ff8`, boots the active slot's configuration with `-recovery` appended,
  the one that carries `ramdisk-1`, on any of three triggers: a mode the
  bootloader passes, `bootmode` 3, and `boot-recovery` at the start of
  `misc`. On `bootmode` 3 it runs `idme bootmode 1` at once, at `0x4205c`,
  so the trigger is good for one boot: stock was started with it, its
  command line had `root=/dev/ram0`, and `/proc/idme/bootmode` read `1` in
  TWRP. An Echo whose TWRP does not start is in stock again at its next
  restart. The loader answers `brownie-rec-11` when both of its
  commands returned 0, one character for each, and the plan stops before the
  restart on anything else. Stock boots with
  `mtk_boot=run boot_rd_img;bootm ${loadaddr}#${loadcfg};reset`, and
  `boot_rd_img` reads the active slot's boot volume whole, as
  `bootimage_size` is the volume's size; the packer needs nothing more for
  it, as it already puts the TWRP ramdisk into `ramdisk-1`, which every
  `-recovery` configuration names. `recovery-b.json` holds the slot loader's
  five changes and its own hook and strings.
- **The rooted bootloader has a button hook, to start TWRP with no pads.**
  Volume up is SoC pin 40, `KPROW0`, and reads 0 while it is held: the stock
  kernel's device tree gives gpio-keys' `volumeup` that pin, a GPIO input
  with its pull up. Stock asks `get_bootmode`, at payload offset `0x1bdc`,
  five times in a boot, and on 8 it boots slot B's recovery by itself:
  `boot_partition` is set to `boot_b`, `loadcfg` takes the configuration
  with `-recovery`, and bootargs gets `root=/dev/ram0 rw`. So the hook only
  answers 8. The first stage does not leave the pin as the tree has it,
  [in either of two ways](#the-button-hook), so the hook sets it itself
  first: five registers of the GPIO block at `0x10005000`, each read, some
  bits cleared and some set, only pin 40's own. What each register means was
  read from stock U-Boot's own pinctrl, which sets them for inputs and
  outputs: at `0x150` the direction, 1 output; at `0x470` the input enabled;
  at `0x870` the pull on; and at `0x910` down when its bit is set and up
  when clear. The mode register, at `0x220`, is the pin's own field, three
  bits, and 0 is GPIO. The hook then waits eight million turns of a loop
  that writes nowhere, ten-odd milliseconds, and reads the pin at
  `0x10005010`, bit 8: data in lies 16 bytes past the block's address, one
  register a bank of 32 pins. Its entry is a branch to 192 bytes at
  `0x151b8`, the zero padding the linker left before the exception vectors,
  which it aligns to 2048 bytes: no instruction, word or relocation of the
  stock payload names it. The pin is read once, at the first of the five,
  and the answer is kept in a byte after the code, before a table of the
  five settings. `uboot_button.S`, beside the tables, is the hook's
  assembly, and where llvm is installed a test assembles it to the table's
  bytes. In the emulator, on both ways the Echo gave, a held key answers 8 at
  both of the first two asks and an untouched one goes on into stock's own
  entry; on the Echo, [a loader in the RAM ran it with the button
  held](#the-button-hook), and an Echo with it in its `uboot_a` booted
  rooted Fire OS with the button up and TWRP with volume up held.
  Cannoli's hook, in `uboot_buttons.S`, reads a chip over I2C and
  overrides `mtk_boot`; Brownie's needs no command.
- **The payload is AArch64 code**, as Cannoli's is, loaded at `0x44e00000`,
  and it keeps its functions' names in it, `resize_boot_volume` among them.
- **Its device tree is another.** Cannoli's two largest patches edit the
  device tree embedded in the payload, enabling I2C4 for its action button.
  Brownie's tree is at `0xe95e8` in its payload, 12381 bytes against
  Cannoli's 12807, and its buttons are its own.
- **Brownie's U-Boot has what Cannoli's lacks:** `resize_boot_volume`, which
  [keeps the boot volumes at 50 blocks](#the-recovery-must-be-smaller), and
  one string for reading an anti-rollback version from its boot arguments.
  It lacks the `mtk_recovery` command Cannoli's has.
- **BL2 verifies U-Boot under another key.** The key store in
  `brhgptlk_0.img` lies at `0x37d58`, not `0x394d8`, and holds two keys,
  `key-dev` and `key-daa`, both required. `key-dev` verifies the U-Boot and
  the TEE. Its modulus is `NAND.key` in `firebreak/devices/brownie.py`.
- **The unsigned `hashed-nodes` flaw holds.** Brownie's U-Boot FIT has the
  same nodes, signed the same way, so the resealing that lets a patched
  payload verify applies, and the Echo's bootloader started the resealed
  loaders: `fit_verify_configed_sign key-name-hint: dev, result: 0`.

A table is made as Cannoli's were: each change a checked preimage and its
replacement, the whole stock payload and the whole patched payload pinned by
SHA-256, `stock_payload_sha256` the hash above. `load` in
`firebreak/devices/brownie.py` is empty and is to stay so: Cannoli's recovery
loader embeds a boot command with a size for firebreak to replace, and
Brownie's, started in the RAM, embeds none, so `loaders()` writes nothing
into it. `Nand.recipes` names the four images; Cannoli's five are the
default.

## Connect USB

Brownie's bootloader is reached over a six-pad header under the rubber foot,
on the base side of the board. The pads are not Cannoli's: do not take
Cannoli's picture for Brownie's board.

| Pad | Signal |
| --- | --- |
| TM48 | USB D+ |
| TM49 | USB D- |
| TM80, TM92 | GND |
| TM91 | 12 V input: tape over it before soldering |
| TM13 | a sense line near 0.5 V, not needed |

> [!WARNING]
> TM91 carries 12 V. Tape over TM91 before soldering anything else.

The bootloader shows itself on USB as `0e8d:2000` after power-on, and not
for long, so a step that needs it asks for the Echo's power to be cut and
connected again while firebreak listens.

## Prepare the host

With the [prerequisites](../README.md#install) installed, one rule lets
firebreak reach the Echo's bootloader, the loader in its RAM, its rooted
Fire OS and its TWRP over USB. On Linux, from a checkout:

```sh
sudo groupadd -f plugdev
sudo install -m 644 contrib/73-brownie.rules \
  /etc/udev/rules.d/73-brownie.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Log out and back in if your account was added to either group. A user at
the machine needs neither: `TAG+="uaccess"` in `contrib/73-brownie.rules`
covers a local desktop session, and the groups matter over SSH or on a host
without systemd's `uaccess`.

## What firebreak downloads

| Piece | Where from | What it is |
| --- | --- | --- |
| The 8349 OTA | Amazon's own server | the stock system, boot and bootloader images; downloaded whatever build `stock` puts back, since TWRP and the loaders are made from it |
| Another build's OTA, where `stock` is given the build | the same | that build's own stock images |
| `twrp-brownie-<version>-<date>.zip` | [Brownie's release][recovery] | the TWRP ramdisk and its headless graphics library |
| `brownie-adbd-<hash>.zip`, `brownie-tools-<hash>.zip`, `ubivol.img` | [Brownie's release][recovery] | the adb daemon, `magiskpolicy` and the UBI helper |

All four come from Brownie's own release, and nothing from Cannoli's, so a
change to one Echo's release never reaches the other. None of the three
helpers knows an Echo: the programs in them are Cannoli's, byte for byte,
which Brownie's tree packs again under names of its own, with notices that
name it. The daemon is AOSP 7.1.1's, and Brownie's rooted Fire OS is 7.1.2
for the same 32-bit ARM: the Echo runs it, byte for byte as downloaded, for
its root adb.

[recovery]: https://github.com/Gamer92000/twrp_device_amazon_brownie/releases

## Unlock and root

```sh
uv run firebreak unlock --device brownie
```

As for Cannoli, firebreak downloads what it needs and asks before the first
write. The run is Cannoli's without its firmware upgrade:

1. Slot B gets TWRP through the Echo's USB loader, a second loader is
   started in the RAM that selects slot B and asks stock U-Boot for its
   recovery, and the Echo restarts into TWRP.
2. Slot A, slot B and the boot metadata are backed up to this computer, in
   `<data>/firebreak-backups/brownie-<serial>`.
3. firebreak makes the rooted system image on this computer. The seven edits
   are Cannoli's; the SELinux policy is `magiskpolicy`'s, in recovery's
   memory, and the Echo's kernel reads every changed file back before
   anything is written.
4. Slot A gets that image, the stock boot image and the rooted bootloader,
   each read back and compared, and the bootloader selects slot A.

[What has run on an Echo](#what-has-run-on-an-echo) lists what has, and what
has not.

A port goes on as a layer, `--overlay LAYER.zip`, exactly as on Cannoli;
[cannoli.md](cannoli.md#a-port-on-top-layers) has the format. A layer names
the Fire OS build it is made for, any of the six, and the Echo comes out on
that build, whatever it ran.

Rooted Fire OS takes adb from this computer's key alone, as on Cannoli, and
`--insecure-adb` leaves it open to any computer. Run again on an Echo in
rooted Fire OS, the command roots it again through the loader and TWRP for
the three reasons [Cannoli's](cannoli.md#run-again-on-a-rooted-dot) does:
layers given, a listed build older than 8349, 8149, 8338, 8344 or 6562,
which is asked about first and has 8349 put in its place, or an adb that is
not what the run asks for. An Echo locked to another computer's key is
taken back in the same way, by `unlock` and by `stock`. Otherwise it says
the Echo is rooted and writes nothing. From TWRP, started with Volume Up,
the command carries on with the backup, as it does for a run that stopped.

## Other builds

Echoes ship on, and Amazon updates them to, other builds than 8349, **8888,
Fire OS 6575.1** among them. `unlock --device brownie` roots an Echo on
8888 on **8888**, as it roots an Echo on 8349 on 8349. All six builds
firebreak lists ship one bootloader, U-Boot and TEE, and the loaders are
patches on that U-Boot, so each of them is rooted where it stands, where
firebreak's other Echoes keep a build from 8349 on. In TWRP, firebreak
tells which build slot A holds by hashing its boot image against the six
the survey read. Then:

- **A listed build**: rooted on that build. The rooted system image is
  made on this computer from that build's own OTA, and that build's stock
  boot image goes back on. No Echo has yet run rooted 8149, 8338, 8344,
  6562 or 8888, and firebreak says so before it writes it; `--force`
  answers for it. The one Echo the route ran on was on 8149, and got
  rooted 8349, as every Echo did before.
- **A boot image left half-written**, as a run that stopped while it wrote
  `boot_a` leaves it, or an empty `boot_a`: rooted 8349 is written over it,
  or the build a layer names, and firebreak says so. That needs the backup
  the stopped unlock made on this computer; without it firebreak stops with
  nothing written.
- **Any other build**: firebreak stops, and nothing is written to slot A.
  TWRP is in slot B; [Restore stock](#restore-stock) puts a stock build
  back.

The route puts no other firmware on an Echo for any of these: the U-Boot it
writes to `uboot_a` is the one every build ships, with its patches on, and
it writes no TEE and no bootloader at all, nor `system_b`. TWRP is made
from the 8349 OTA whatever the Echo holds.

## Afterwards

An Echo that has run the route holds rooted Fire OS in slot A, with the
bootloader that starts it, and TWRP's kernel over the stock system in slot
B. Slot A is the one started.

The rooted bootloader carries a button hook, and an Echo has booted by it:
from the bootloader in its `uboot_a`, rooted Fire OS with the button up and
TWRP with volume up held. Holding volume up from before the power goes on
until TWRP answers starts slot B's TWRP. Stock U-Boot takes its own boot
mode 8 for that boot and writes nothing, so a restart from TWRP boots
rooted Fire OS again, as the same Echo did. TWRP has no screen, and says it
is up on the Echo's light ring, which fills in TWRP's orange once its adb is
ready:
[the light ring](#the-light-ring) has what else it can show. The Echo's USB
loader is the other way in, as it was for the
unlock: `recovery-b` selects slot B and asks stock U-Boot for its recovery,
and a run of `unlock` or `stock` starts it itself when the Echo is not in
TWRP. Taken that way, slot B is active in `misc`, and a restart from TWRP
boots slot B's stock system, not rooted Fire OS: `select-a`, started in the
loader the same way, makes slot A the one booted again. If rooted Fire OS
does not start, the bootloader counts slot A's tries down and starts slot B
after seven.

Do not use TWRP's generic wipe, format, or ZIP installation on this Echo.
Those operations have not been validated for its NAND layout.

## The eFuse

An Echo's bootloader keeps a version in its eFuse for each kind of firmware
it starts, on a Brownie its TEE and its U-Boot. Before it starts an image it
reads the version the image declares. One that declares less than the
eFuse's is refused and never starts; one that declares more is burned into
the eFuse first. The bootloader's own version is burned upward only. So an
Echo that has run a newer firmware may be left unable to start an old one
that is written back to it. This is the code a Dot's bootloader has for two
kinds fewer, read on 2026-12-13 from the one bootloader all six builds
ship; [the devices doc](devices.md#brownie) has it.

firebreak writes no build the eFuse would refuse. On a Brownie the route
writes no TEE and no bootloader, so its U-Boot is what the eFuse can refuse:
the stock one that `stock` puts back, and the rooted one that `unlock`
installs, which is that U-Boot with its patches. Before `stock` or
`unlock` writes anything it reads in TWRP the version each of the two U-Boot
volumes declares, and stops where the build's declares less:

> Fire OS 8349's U-Boot declares anti-rollback version 1, below the 2 this
> Echo's firmware already runs, so its eFuse would refuse it. Nothing was
> written

A volume that holds no U-Boot firebreak can read declares nothing, so an
Echo whose volumes hold no usable image is stopped for nothing; a read that
fails or comes back short stops the run. Every listed build's U-Boot is the
one `unlock` writes. Where the Echo's U-Boot declares less than the build's,
or none firebreak can read, `stock`'s question says the write may be
one-way.

Every build firebreak lists declares TEE 1 and U-Boot 1, with 1 for the
bootloader, read from each OTA with firebreak's own readers. So no listed
build is refused after another has run, and the check stops nothing among
the six. It is there for a build firebreak has not read, should its
firmware declare more. What a Brownie on firmware older than 6562 carries,
nothing has read.

## Restore stock

```sh
uv run firebreak stock --device brownie
```

This puts the stock 8349 system, boot image and bootloader back on both
slots from the OTA, read back and compared, and selects slot A. Userdata is
not touched, stock's own U-Boot goes back to `uboot_b` with the rest, and
`uboot_a` loses the button hook with it. It ran on a Brownie on
2026-12-06, which had rooted Fire OS and a port on it, and the Echo came up
in stock Fire OS.

To put another listed build back instead, name it:

```sh
uv run firebreak stock --device brownie 8888
```

`firebreak builds` lists the six, newest first: 8888, 8349, 8344, 8338,
8149 and 6562. Each is put back from its own OTA, with its own system and
boot image; the U-Boot is one in all six. All six declare the same
anti-rollback versions, so [the eFuse](#the-efuse) refuses none of them
after another has run, and firebreak reads the Echo's own before it writes
to be sure of it. Each build but 8349 asks first, since no Echo has yet
been restored to another with it. TWRP, and the loaders that run in the
Echo's RAM, are made from the 8349 OTA whatever the build, so `stock 8888`
downloads both OTAs.

## What has run on an Echo

On one Echo, every stage of the route ran, a stage at a time and through
firebreak's own functions, with scripts outside the command. The bootloader
took firebreak's own loaders over its USB loader; TWRP started from slot B;
slot A, slot B and the boot metadata were
backed up to the computer; the published policy tool patched the policy in
recovery's memory; the image was built on the computer; the Echo's kernel
mounted it through a loop device and read every changed file back, alike;
slot A got it with the stock boot image and the rooted bootloader, and the
Echo booted into it: root adb over USB that asks for no key, given by the
daemon from Cannoli's release, SELinux enforcing, and no updater running.

The rooted bootloader carries a button hook, and the same Echo has booted by
it: rooted Fire OS with volume up up, TWRP with volume up held from before
the power went on, and rooted Fire OS again on a restart out of that TWRP,
`misc` and IDME as they were. [The button hook](#the-button-hook) has what
was read.

Then the command itself ran, from TWRP, with a port's layer
([layers](cannoli.md#a-port-on-top-layers)): with the Echo started in TWRP by
the button hook, `unlock --device brownie --overlay` took the second half of
the route through the command. It found the backup that earlier run had made
and validated it instead of reading the volumes again; the published policy
tool patched the stock policy in the Echo's recovery with firebreak's root
rules and then the layer's own four steps; the image was built with the
layer's files in it, 118788096 bytes inside the 124944384-byte volume;
`system_a`, `boot_a` and `uboot_a` were written and each read back; `select-a`
was started in the loader, whose bootloader answered 23 s into its listening;
and the Echo restarted into rooted Fire OS with root adb and the port
starting. A first run wrote all three the same way and then stopped at that
listening: nothing power-cycled the Echo in the three minutes it listens for,
and it ended with `No preloader appeared`. Run again from TWRP, it wrote all
three again and went on. That firebreak, from rooted Fire OS, said the Echo
was rooted and wrote nothing, layer or none; it now roots the Echo again,
which has not run on an Echo.

On 2026-12-06 the same Echo ran both commands whole. `stock` put Amazon's
8349 back on it, and the Echo came up in stock Fire OS. From that stock
Echo, `unlock --device brownie --overlay` then ran from start to end: TWRP
written to slot B through the loader's window, the Echo restarted into it,
the backup, the policy, the image with the layer in it, slot A written and
selected, and rooted Fire OS with the port running. Nothing had to be run
twice.

Not yet run on an Echo:

- the published release, `recovery-2026-12-06`, and its download. Every run
  so far took the recovery from a build on that computer, in firebreak's
  cache. The release's recovery was built from the tree's tag and differs
  from that one only by its build stamps; its daemon, policy tool and UBI
  helper are the programs that ran;
- `stock` with any build but 8349, and `unlock` on any build but 8349:
  every image was read from its OTA on a computer and checked against the
  survey, and the seven edits apply to each build's system files. The
  policy of 8888 is 8349's. Neither has run on an Echo;
- the read of an Echo's build by its boot image, the reads [the eFuse
  check](#the-efuse) makes in TWRP, and its refusal of a build: all have run
  on a computer against the images of the six OTAs, and on no Echo. The one
  Echo the route ran on was on 8149 and got rooted 8349; the unlock roots
  such an Echo on 8149 now;
- a layer putting its build on an Echo: the run with a layer was on an Echo
  already on the build the layer was made for, 8349; `unlock --overlay` on
  an Echo on another build, stock or rooted, has run on a computer and on no
  Echo;
- the command run again on a rooted Echo, through the loader, to put a layer
  on, 8349 in place of an older build, or another adb;
- the image locked to the computer's adb key, `/adb_keys` with
  `ro.adb.secure=1`: the Echo above had no key. The table's adb row is that
  image's, made with `--insecure-adb` today;
- any Echo but that one.

Until each has, treat a first run as a test: keep the soldered connection,
and expect to run the command again rather than lose the Echo.
