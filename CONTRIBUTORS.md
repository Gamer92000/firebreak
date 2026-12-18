# Contributors

These people reported, tested or changed firebreak. The README's
[Credits](README.md#credits) name the work firebreak builds on.

- Astronaut Jones reported an Echo Dot (3rd Generation) Refresh whose unlock
  stopped at an unexplained IDME read
  ([#246](https://github.com/bboe/firebreak/pull/246)), and that an unlisted
  older Fire OS 6 build stopped `unlock`
  ([#250](https://github.com/bboe/firebreak/pull/250)).
- [Bakey Zhang](https://github.com/yes999zc) unlocked a Dot whose LK predates
  `lk_build_desc` ([#79](https://github.com/bboe/firebreak/pull/79)).
- bedbug1226 reported that a held Echo Dot (3rd Generation) missed its bootrom
  on Windows, and tested the fix
  ([#245](https://github.com/bboe/firebreak/pull/245)).
- [Bluecube](https://github.com/PurpFrame) reported a run with no cache
  directory ([#61](https://github.com/bboe/firebreak/issues/61)).
- [BuroShi](https://github.com/BuroShi) reported a Cannoli whose TWRP did not
  show on USB from a Windows checkout with CRLF scripts
  ([#4](https://github.com/Gamer92000/gamer-firebreak/pull/4)).
- Ddraiga reported a `report` on an Echo Dot (2nd Generation) in TWRP that
  could not tell which Echo it was
  ([#285](https://github.com/bboe/firebreak/pull/285)), and a stop with no
  advice when the Echo did not reconnect
  ([#286](https://github.com/bboe/firebreak/pull/286)).
- [FixupElectronik](https://github.com/FixupElectronik) read a crumpet's
  bootrom and flash in
  [echo-dot-assist#135](https://github.com/Gamer92000/echo-dot-assist/issues/135),
  which showed why that unlock stopped
  ([#246](https://github.com/bboe/firebreak/pull/246)).
- [gordon333](https://github.com/gordon333) reported a Dot whose bootloader no
  fastbrick image unlocks
  ([#73](https://github.com/bboe/firebreak/issues/73)).
- [Ian Duffy](https://github.com/imduffy15) sent the sizes and hashes of a
  factory Cannoli's firmware, older than every surveyed build and taken to be
  the 2022 launch firmware
  ([#1](https://github.com/Gamer92000/gamer-firebreak/pull/1)).
- IanC reported that an unlisted older Fire OS 6 build stopped `unlock`
  ([#250](https://github.com/bboe/firebreak/pull/250)).
- [Jonas Wolf](https://github.com/jwtue) rooted a Laser with the OS
  builder's bundle, built in WSL2 and flashed from native Windows 11
  ([#7](https://github.com/Gamer92000/gamer-firebreak/issues/7)), reported
  the Windows flash stop and wrote its fix with the Windows driver notes
  ([#8](https://github.com/Gamer92000/gamer-firebreak/pull/8)), and wrote
  the first pure-Python ext4 writer, on which `firebreak/ext4.py` is built
  ([#9](https://github.com/Gamer92000/gamer-firebreak/pull/9)). Found CRLF
  scripts in a Cannoli recovery built on Windows
  ([#14](https://github.com/Gamer92000/gamer-firebreak/pull/14)), and
  reported in #12 a Cheesecake on the launch firmware whose light ring
  stays dark, and that a layer's mirror script found no `sh` on Windows
  ([#12](https://github.com/Gamer92000/gamer-firebreak/issues/12)).
- [Julian Imhof](https://github.com/Gamer92000) asked for root adb that any
  computer can use, over USB and Wi-Fi
  ([#282](https://github.com/bboe/firebreak/pull/282)).
- [mbaryol](https://github.com/mbaryol) reported the missing fastboot driver
  on Windows ([#72](https://github.com/bboe/firebreak/issues/72)).
- momro reported a radar run that stopped at `waiting for TWRP` on a USB path
  that lost fastboot's replies, and asked whether a power cycle needs a
  button held.
- [Peter Petrov](https://github.com/dilirity) proposed the Homebrew uv formula
  ([#187](https://github.com/bboe/firebreak/pull/187)).
- [Reddol](https://github.com/Arjenlodder) tested `main` on Windows after
  #14 and had TWRP answer without #4's changes, and reported that a layer's
  mirror script found no `sh` there
  ([#4](https://github.com/Gamer92000/gamer-firebreak/pull/4)).
- [Th0masMa](https://github.com/Th0masMa) reported an Echo Dot (2nd
  Generation) that `twrp` left on amonet v2's bootloader over amonet v1.1.0's
  partition table
  ([EchoMuse#1350](https://github.com/wilbowes/EchoMuse/issues/1350)).
- [Wil Bowes](https://github.com/wilbowes) reported that Homebrew has no uv
  cask.
