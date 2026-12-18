# Troubleshooting

## USB

- A ring that stays solid blue at the fastboot gesture can mean a cable that
  carries power but no data, or a bad USB connection. Try another cable, then
  another port. On Windows it can also mean the
  [drivers](https://github.com/bboe/firebreak#windows) are missing.
- A ring that restarts instead of reaching TWRP, blue with about a second of
  turning cyan and little or no white, has been a USB port that cannot power
  it. To tell, hold the + button with the device on a USB wall charger: a ring
  that reaches white there means TWRP runs. Then use another port. A USB 3
  port on the computer itself, with nothing else on it, is the most reliable.
- An Echo that drops off USB during a TWRP step, more than once, has also been
  a port that cannot power it. Where the run says boot0 may hold no
  preloader, run firebreak again first. If it fails the same way, unplug the
  Echo, run firebreak again, and plug it into another port.
- A run that stops at `waiting for TWRP` after the fastbrick, with the Echo's
  ring green, has been a USB path that loses fastboot's replies. The Echo was
  back in its stock fastboot, and `fastboot getvar all` there stopped partway
  with `Status read failed (Protocol error)`. Reported 2026-12-07 on a desktop
  whose ports all sat behind hubs on its mainboard; the same Echo unlocked
  from a notebook. Try another cable, a port on the computer itself, or
  another computer.
- A `/system` write that keeps failing with `failed to read copy response: EOF`
  can mean a poor USB connection. Unplug both ends of the cable, plug them back
  in firmly, and try another cable if it fails again.

## Windows

- From inside WSL the Cannoli preloader cannot be caught: its USB window is
  shorter than a second, and usbipd-win attaches too late and loses the
  binding again on the next power cycle. Run the whole Cannoli install
  natively on Windows instead, with adb and fastboot on PATH; pyserial then
  opens the preloader as a COM port through usbser.sys.
- A Laser, an Echo (4th Generation), needs no WSL: firebreak makes its rooted
  image in Python, with no loop mount, so `unlock --device laser` runs
  natively on Windows as a Cannoli's does. The bundle route it replaces had
  to be built in WSL2 and flashed from native Windows, and that split rooted
  a Laser on 2026-12-15. Of the route as it stands, the preloader's window,
  the writes to slot B and TWRP's start have run on one Windows computer, on
  2026-12-18, and no write to slot A has. Laser's preloader, `0e8d:2000`,
  opens as a COM port the same way.
- On Windows `adb shell` reads its stdin as text, whatever adb's version,
  and ends what it sends the Echo at its first 0x1a byte; nothing reports
  it. Laser's `stock` and `unlock`
  stream an image over adb's stdin, so both send a 1 KiB probe first, and
  where it comes back cut each image goes to the Echo as a file, in
  pieces, which takes a little longer and needs no other adb: firebreak says
  so in `This computer's adb cuts what it sends at 0x1a`. Where adb carries
  nothing at all, the run stops with nothing written. Before the probe, a
  cut stream showed as `Readback mismatch: system_a` on a write that ended
  early, and the Echo kept coming up in TWRP.
- Laser's RAM loader enumerates its fastboot as `USB\VID_1949&PID_02C0`, a
  "USB download gadget", not `1949:0660` as on Cannoli. It needs Google's
  "Android Bootloader Interface" driver (AndroidUsbDeviceClass), which Device
  Manager filed under the manufacturer **TP-LINK** on the one laptop that
  has flashed one, so a search by Amazon's name finds nothing: assign it
  there by hand. Without it the run stops with "The RAM loader's fastboot did
  not appear".
- The drivers have x86 and x64 builds only, so on Windows on ARM the steps
  that use fastboot or the bootrom cannot run.
- UsbDk has run on Windows 11 23H2. mtkclient reports it broken on 25H2
  (build 26200).
- On a Windows older than 11 23H2, `tar` cannot unpack a `.7z`. It prints an
  error, but PowerShell runs the rest of the setup. An Echo Dot (3rd
  Generation) then stops because it finds no libusb. Unpack
  `VS2022\MS64\dll\libusb-1.0.dll` from `%TEMP%\libusb.7z` into
  `%LOCALAPPDATA%\Programs\libusb` with 7-Zip, and keep its folders.

## An Echo Dot (5th or 4th Generation) whose TWRP does not answer

`unlock` and `stock` put TWRP in slot B and restart the Echo into it, then
wait three minutes for its adb. When they give up, they say what this computer
saw of the Echo on USB and what to do; [the Cannoli
guide](cannoli.md#if-twrp-does-not-answer) has the cases. `unlock --device
laser` waits for an Echo (4th Generation)'s TWRP the same way, and [the
Laser guide](laser.md#if-twrp-does-not-answer) has its cases, none of which
has run on a Laser. What they rest on:

- On Cannoli a running TWRP keeps the ring turning, so a turning ring is no
  sign that the recovery failed. The trigger of each LED in the recovery's
  device tree is the kernel's own boot animation, and Cannoli's recovery has
  nothing that takes the ring over, so the animation goes on for as long as
  TWRP runs. Two Dots whose ring turned, on 2026-12-04 and 2026-12-08, were
  taken for a boot loop before the kernel and for a recovery missing its
  board's device tree; the first finished its install from a MacBook. On
  Brownie, TWRP fills its ring in orange once its adb is ready, and Laser's
  recovery does the same, by a script its own tree carries, which lit the
  ring on the one Laser to run it: there a ring that keeps turning says
  that the script did not start, and nothing about whether adb will
  answer. On an
  Echo Dot with Clock (5th Generation), Cheesecake, nothing in the recovery
  drives the clock display: on the one that has run it, on 2026-12-16, the
  display stayed dark, by the tester's account.
- TWRP is not an Amazon or a MediaTek device on USB. It is Google's
  `18d1:d001`, named `Cannoli-TWRP`, `Brownie-TWRP`, `Cheesecake-TWRP` or
  `Laser-TWRP`. A
  search for an Amazon
  device in Device Manager finds nothing: on Windows without a driver it is
  under Other devices, and `adb devices` stays empty.
- On Windows, TWRP has answered adb: two installs run natively from Windows
  had it answering (2026-11-18 and 2026-11-26, on the earlier route), and
  neither report says a driver was chosen for it by hand. The README's setup
  adds none for it, as that fastboot driver matches `0bb4:0c01` alone.
  Where Windows lists the Echo and `adb devices` stays empty, choose a driver
  for it by hand, as the Cannoli guide's [If TWRP does not
  answer](cannoli.md#if-twrp-does-not-answer) says; that has not yet been
  done on a Dot. No failing run has said what Windows listed, and firebreak's
  wait now does.
- Where Windows lists nothing from the Echo after the loader wrote slot B,
  the recovery may hold the checkout's line endings. Git for Windows checks
  text files out as CRLF, and a checkout made before `.gitattributes` kept
  the packed scripts LF keeps its CRLF copies after a pull, so
  `git ls-files --eol firebreak/assets` then says `w/crlf` for a `bind.sh`
  or a `usb.rc`. Delete `firebreak/assets` and check it out again with
  `git checkout -- firebreak/assets`. The recovery is built anew on each
  run, so nothing else has to be cleared.
- Nothing is written while the Echo waits, and only slot B is written before
  it, so stock Fire OS is still in slot A.

To look for it on Windows, in PowerShell:

```powershell
Get-PnpDevice -PresentOnly | Where-Object InstanceId -match 'VID_18D1&PID_D001'
```

To tell whether the recovery's kernel was started, on a Cannoli with slot B
still selected: hold the action button from before the power goes on until the
Echo's bootloader answers in fastboot, as `1949:0660`, and run
`fastboot getvar product`. [What it answers](cannoli.md#what-fastboot-getvar-product-answers)
names the program the Echo is running. None of this has run on an Echo in
this shape: it is read from the loader's command.

- `cannoli-lgoprb-v4-?` is the loader firebreak wrote to slot B. Its boot
  command ends in `fastboot usb 0`, so had it failed to read TWRP's image or
  to start the kernel, the Echo would have come up in this fastboot and not
  in TWRP. The kernel ran, and the recovery's USB is what did not come up:
  the computer's driver is the first thing to check.
- `cannoli-lgoprb-v4` is the Echo's own bootloader, with slot B selected. It
  boots TWRP's image as an ordinary boot, without the ramdisk, which turns
  the ring the same way. That is a fault in the route.
- A button that brings up no fastboot at all counts as the first answer.

To go back to stock Fire OS from there, with that fastboot still answering:

```sh
fastboot set_active a
fastboot reboot
```

That started stock Fire OS from slot A on a Cannoli each time it was tried,
three of three (2026-12-04). `stock` is no help there either: from an Echo
that shows nothing on USB, it puts TWRP in slot B and waits for it as well.
TWRP takes adb from any computer, so another computer, a Mac or one on Linux,
finishes the install as well.

## An Echo Dot (2nd Generation) or Echo (2nd Generation) with no light

Use `firebreak short` when the Echo shows no light and gives no fastboot, or
when its bootloader is one no fastbrick unlocks. It reaches the Echo's bootrom
by shorting its eMMC bus as it powers up, and holds it there. The run after it
joins that payload with no second short, so this is how a target run starts
on an Echo that cannot reach fastboot.

The short does not apply to an Echo Dot (3rd Generation), and `short` refuses
one. Run the target you want, such as `uvx firebreak@latest unlock`, and when
it asks, hold the action button from before you plug it in until the run says
the bootrom answered. That reaches its bootrom with the case closed.

1. Open the Echo with a Torx T8 screwdriver. On an Echo (2nd Generation),
   follow [iFixit's main board
   guide](https://www.ifixit.com/Guide/Amazon+Echo+2nd+Generation+MLB+Board+Replacement/114704)
   through step 8, and leave the board in. Lift the shield's lid off the eMMC
   by its corners; its metal frame stays on the board.
2. Find the passive marked in [this
   photo](https://xdaforums.com/attachments/short2-jpg.6273804/), in the row
   between R60 and C52 beside the eMMC ([where that is on the
   board](https://andygoetz.org/blog/2022/05/echo-dot-v2-dumping-emmc/)). Do not
   use C52, which is a capacitor. An Echo (2nd Generation) has the same parts
   in the same place, on a board marked `30-002527`.
3. With the Echo unplugged, run
   `uvx firebreak@latest short --device biscuit` on a Dot, or
   `uvx firebreak@latest short --device radar` on an Echo (2nd Generation).
4. When firebreak prints "Short … test point and plug it in", hold a wire from
   that passive to the shield frame beside it, which is ground, and plug the
   Echo in. An Echo plugged in before that message can go unseen. On "Short …
   missed", unplug it and try again.
5. Take the wire off when firebreak prints "The short may come off now".
6. Leave the Echo plugged in, and run the target you want, such as
   `uvx firebreak@latest unlock`. A power cycle loses the hold.

## An eMMC that sends nothing

A run that stops with "amonet's payload answered, but the eMMC sent no data",
or with "amonet's payload sent no acknowledgement" after a write, reached the
Echo's bootrom and started amonet's payload, but the eMMC gave that payload
nothing back. A short still held when the payload starts does
this, so take the wire off when firebreak says. Otherwise unplug the Echo for
a few minutes and run firebreak again once.

If it fails the same way again, the eMMC has most likely failed. On one Echo
Dot (2nd Generation) with a Samsung eMMC, the chip answered neither reads nor
writes. firebreak reaches the eMMC from the bootrom only through that
payload, so it cannot repair such an Echo.

## An Echo rooted by an older firebreak

An Echo rooted on Fire OS 6 by firebreak 1.1.x or earlier lets anyone on its
network into its root adb. One rooted by 1.0.0 or earlier also has only a
raised build number against Amazon's updates. Amazon's update server offered
nothing to that number on 2026-11-11, but `otad` still runs and the hosts file
blocks nothing.

On a Fire OS 6 build older than the default, 8888, run a plain `unlock`. It
downloads the default, reboots the Echo into TWRP and installs it over the old
build. It adds what is missing, and the Echo keeps its setup. The install
replaces `/system`, so the run asks first; anything added there has to be
installed again.

On the default build, a plain `unlock` says the Echo is rooted and stops. To
add what is missing there and keep the setup, start in its TWRP:

```sh
uvx firebreak@latest twrp
uvx firebreak@latest unlock
```

From TWRP, the unlock installs `boot-root.zip` again, blocks updates and
locks adb in each Fire OS 6 slot, and starts Fire OS.
`unlock --factory-reset` also adds them, but installs Fire OS 6 again and
erases the Echo.
