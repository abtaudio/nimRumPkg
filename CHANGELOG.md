# Changelog

Notable changes to nimRum. This is a curated summary for users, not an
exhaustive commit log — see the git history for every change.

The format is based on [Keep a Changelog](https://keepachangelog.com/).

## [2.10.0]

Ships nimRumLib 3.10.0. Update TX and every receiver together: the status
interface between the library and the Python package changed.

### Added
- Web UI: how long ago each speaker last replied, instead of a guess at "Lost".
- Web UI: how many devices TX hears, and a warning when there are more devices
  sending to TX than it can keep track of.
- Web UI: an alarm when the selected source is silent.

### Changed
- Source selection: the most recent event wins. A source picked in the Web UI
  is no longer locked in, and an S/PDIF input whose signal comes back asks to
  become the active source again.
- A latency change made at runtime is saved to `txConfig.yaml`.
- Values in `txConfig.yaml` that would stop TX from starting are rejected when
  saving from the Web UI, and tolerated when loading.
- Better synchronization right after start-up.

### Fixed
- Too many devices on the network could corrupt TX's memory.

## [2.9.0]

Ships nimRumLib 3.9.0.

### Added
- Web UI: latency guidance over the last 24 hours - the lowest latency each
  speaker could have kept up with, which speaker limits the system, and how
  often a speaker ran out of audio.
- Web UI: tooltips that also work on touch screens.
- WiFi setup files that stop background scanning and power saving from
  disturbing playback, installed by `setup-device.sh` and described in
  `doc/INSTALL.md`.
- TX writes a `txConfig.yaml` template on first start.

### Changed
- Better synchronization accuracy and stability.
- Faster and cleaner recovery after the transmitter restarts or audio drops out.
- Switching audio source takes effect sooner.

### Fixed
- Speaker groups and mute state now stay with the right speaker when speakers
  are enabled or disabled.
- The Web UI now starts on Python 3.9 (Raspberry Pi OS Bullseye).
- The topology view works in browsers without Pointer Events.
- EQ calibration applied the microphone calibration file with the wrong sign.
  Re-run the calibration for speakers that were calibrated with a mic file.
- Various other bug fixes.

## [2.8.8]

### Fixed
- RX now rejects a non-integer value where an integer is required in the
  config, instead of starting and then crash-looping.

### Changed
- Default log verbosity for RX/TX/source lowered from `warn` to `note`.

## [2.8.7]

- Ships nimRumLib 3.8.0.
