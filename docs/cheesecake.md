# Root an Echo Dot with Clock (5th Generation)

The cheesecake is the cannoli with a clock: the Echo Dot with Clock (5th
Generation), model `AEOCZ`, of 2022. It carries the same MT8519 NAND hardware
and the same A/B slots as the cannoli, so it rides the cannoli route — but with
its own brhgptlk key, its own five loader tables, and a recovery image rebuilt
to answer as cheesecake. `unlock --device cheesecake` runs it.

The general shape of a run — the soldered USB, the RAM loaders, TWRP in slot B,
the rooted system image firebreak makes itself — is [cannoli.md](cannoli.md)'s,
and this page does not repeat it. What follows is what is cheesecake's own.

## Its key

The clock Echo signs its bootloader with a key of its own, read from its
`brhgptlk` beside the cannoli's. The route carries that key, so the loaders it
writes are cheesecake's, signed to be accepted by cheesecake.

## Its five tables

`access`, `select-a`, `select-b`, `recovery-b` and `root-a` are built against
cheesecake's own stock payload, not cannoli's. Two differences make them a port
rather than a copy:

- The region of the payload where U-Boot hides its boot scripts and product
  marker — the help text — sits 48 bytes earlier on cheesecake than on cannoli.
  The first tables built moved the strings but left the code's ADRP and ADD
  immediates pointing at cannoli's addresses, so the product hook answered with
  an empty string and the route stopped at `select-a`. Every code address is
  recomputed for cheesecake's layout.
- The product name is three characters longer than cannoli's, so the status
  character is written at the marker's real `?`, not at cannoli's offset.

`root-a` drops the device-tree patches cannoli's carries — they belong to
cannoli's button-test build, and the clock Echo has no buttons — and keeps
cannoli's flag-write target.

## Its identity

Cheesecake's own tree has published no recovery, so the route borrows the
cannoli tree: its programs run on this hardware, and the ramdisk and recovery
image are rebuilt here from this Echo's own boot image, as the cannoli route
does for itself.

A borrowed tree, however, answers as the Echo it was built for. Cannoli's
reports `ro.product.device=cannoli` and presents `Cannoli-TWRP` on USB, which
fails recovery's product check and is indistinguishable from a cannoli on the
wire. So the recovery image is rebuilt to answer as cheesecake: `named_product`
renames the product in `prop.default`, and cheesecake's own `usb.rc` and
`bind.sh` present `Cheesecake-TWRP`, the name `twrp_models` expects. For the
cannoli and brownie, whose trees already report their own product, the rename
is a no-op.

## Nothing here is one-way

Every cheesecake build from 6562 to 8888 ships the same bootloader and TEE, so
no cheesecake needs the one-way upgrade the cannoli's does. A run can always be
returned to stock with `--target stock`, which puts Amazon's Fire OS 8349 back
on both slots and removes TWRP.

## What `fastboot getvar product` answers

- The access loader answers `cheesecake`.
- The select loaders answer `cheesecake-bcb-1`.
- In TWRP, in slot B, the Echo answers as cheesecake: `ro.product.device` is
  `cheesecake`, and USB presents `Cheesecake-TWRP`.

## What has run on an Echo

A full run has rooted one: Fire OS 6.5.7.5 (NS6575/8349), with root adb. The
five tables above are the ones that run wrote and verified.