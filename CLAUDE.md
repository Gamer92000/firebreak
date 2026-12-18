# CLAUDE.md

firebreak changes the firmware on four Echoes over USB: the Echo Dot (2nd
Generation) (model RS03QR, codename biscuit), the Echo (2nd Generation)
(radar), the Echo Dot (3rd Generation) (donut) and the Echo Dot (5th
Generation) (cannoli, over its own NAND route; docs/cannoli.md is its
guide). The Echo Dot (4th Generation) (brownie) declares cannoli's route;
docs/brownie.md is its guide. So does the Echo Dot with Clock (5th
Generation) (cheesecake), whose unlock has run on one Cheesecake, on 8349:
docs/cheesecake.md
is its guide, lists what it assumes from cannoli and says what has run.
The Echo (4th Generation) (laser), on eMMC, declares the same route, started
through its preloader's USB window; its `unlock` has run on three Lasers, on
8349, and its `stock` on two of them, by their testers' accounts:
docs/laser.md
is its guide, and opens with what bricks a Laser.
README.md has how to
install and run it. `docs/unlocking.md` says why each step is there; read the
section for a step **before** you touch it. Most of it was measured on
hardware rather than reasoned out. Its sections are the general process, and
its `Each device` section holds what one device alone does.
`docs/measurements.md` holds the whole-run readings that belong to no one step:
the ring, the timings, and what an Echo's bootrom does. `docs/plugins.md`
covers the plugin API: devices, unlocks and their plans.
`docs/troubleshooting.md` holds the user-facing fixes the README left out.

This is gamer-firebreak, an unofficial fork of bboe/firebreak, and it is not
on PyPI: users run it from a checkout, as `uv run firebreak`. Upstream is
merged in, so what upstream names `firebreak` keeps that name: the package,
the command, `FIREBREAK_*`, and the paths a run writes on an Echo and on the
computer. Only the repository and the project in `pyproject.toml` are
gamer-firebreak. A run asks PyPI about `gamer-firebreak`, so that it never
offers the official `firebreak` as an upgrade of itself: that package has
none of the Cannoli, Brownie, Cheesecake and Laser routes. A failed run, and `report`,
send people to this repository's issues, not to firebreak's Discord or
tracker.

## Commands

```sh
uvx --with tox-uv tox            # lint, build, then test, as CI runs them
uvx --with tox-uv tox -e lint    # pre-commit-hooks, CodeSorter, markdownlint, ruff, toml-sort
uvx --with tox-uv tox -e build   # dist/: wheel and sdist
uvx --with tox-uv tox -e build,test    # pytest and coverage on Python 3.12, or on $TEST_PYTHON
```

## Rules

- Python 3.12 or later, which uvx downloads where none is installed. There
  are three dependencies, each pinned exactly: pyserial, which the emOS probe
  and the bootrom step open a port with, pyusb, which a donut's bootrom is
  driven over because a serial port cannot reach it, and update_checker,
  which asks PyPI whether a newer gamer-firebreak exists. One extra,
  `brotli`, is pinned the same way and installs only on request: it reads the
  brotli `system` and `vendor` data athena's and theia's OTAs ship, which no
  route needs. Everything else is the standard library. Users run this fork
  from a checkout, as `uv run firebreak`. It is not on PyPI: `firebreak`
  there is the official package, and `uvx 'firebreak[brotli]@latest'` is
  that package with the extra, to survey those two.
- A release is a `v` tag matching `__version__` in `firebreak/__init__.py`,
  which hatchling also reads for the package. `release.yml` publishes the
  wheel to PyPI by trusted publishing and attaches the sdist and wheel to a
  GitHub release. Each release adds its dated section to `CHANGELOG.md` first.
  This fork has no release, and publishes nothing to PyPI.
- Every module but `__main__.py` keeps 90% line coverage, each on its own.
  `test` fails a module below that. CI puts the report in the job summary
  and the HTML in a `coverage` artifact. The tests build their own payloads, boot
  images and tables, and fake adb, pyserial and amonet; none needs a Dot or a
  download.
- The code carries no explanatory comments. The why goes in `docs/unlocking.md`,
  on the section that covers the step. `# ruff: ignore[...]` lines stay.
- Nothing here proves a change but a run on a Dot. Each target has a different
  starting state, and a bug in one route does not show on another.
- Trust `adb shell`'s exit status only in v2.0.0's TWRP and TWRP 3.7.0_9-bboe2;
  elsewhere it can exit 0 whatever happened. It merges the device's stderr into
  stdout, and can cut the tail of the output. A read that decides something ends
  with a marker of its own, at the **end**, and the check requires it. A cut
  md5 is shorter than 32 characters, but the md5 of a read that returned
  nothing is whole, so a hash of `dd`'s output also needs `dd`'s record count.
- The by-name nodes for the bootloader partitions can be RAM decoys in TWRP.
  Write and read back through `/dev/block/mmcblk0pN`.
- An image written with `dd` leaves the partition's old bytes past its end.
  Compare a partition against an image only over the image's exact length.
