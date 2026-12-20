# ubuntu-desktop-a11y

A strictly confined snap providing the accessibility stack for Ubuntu
Core Desktop: the AT-SPI accessibility bus, the Orca screen reader and
the speech-dispatcher backend, all on the stock `core26` base.

The snap is the image's single `org.a11y.Bus` provider, so the greeter,
the first-boot wizard and the user session all reach one accessibility
bus.

Status: shipping with the GNOME variant on the `desktop/26` branch. CI
builds it for amd64 and arm64 and publishes the result as rolling
assets on the `desktop-26-latest` release; the image seeds it and the
snap is never uploaded to the Snap Store. The end-to-end behaviour of
the chain (greeter announcement, wizard speech, login handover) is
documented in the image repository:

https://github.com/canonical/ubuntu-core-desktop/blob/desktop/26/docs/accessibility.md

## What it provides

| App | Payload | Wiring |
|---|---|---|
| `bus` | `at-spi2-core`: `at-spi-bus-launcher`, `at-spi2-registryd`, `accessibility.conf`, `accessibility-services/` | `daemon: dbus`, user scope, activated by `org.a11y.Bus`; owns the `dbus-a11y` slot and runs the private accessibility bus exposed through the `accessibility-provider` slot |
| `orca` | Orca plus the python3/gi, typelib and brlapi/louis bindings (no `brltty` daemon) | plain app, started by the session; client of the snap's own bus (`a11y-bus-client`) and holder of the `reader` role |
| `speech-dispatcher` | `speech-dispatcher`, the espeak-ng output module and `espeak-ng-data` | `daemon: simple`, user scope, socket-activated at `$XDG_RUNTIME_DIR/speech-dispatcher/speechd.sock`; audio leaves through `audio-playback` to the pipewire snap |

Braille is a separate privilege domain: the Python bindings ship because
Orca imports them, but there is no `brltty` daemon and braille output is
disabled by default (see Known limitations).

## Image integration

The snap is seeded into the image and its connections are baked at
image assembly, so nothing has to be connected by hand on a shipped
system. Every edge is required, because `dbus` slots are
deny-auto-connection and the same-snap edges are wired explicitly:

| Plug | Slot | Purpose |
|---|---|---|
| `ubuntu-desktop-a11y:a11y-bus-client` | `ubuntu-desktop-a11y:dbus-a11y` | Orca calls `GetAddress` on the snap's own `org.a11y.Bus` |
| `ubuntu-desktop-a11y:reader` | `ubuntu-desktop-a11y:accessibility-provider` | the reader-role grant set for the private bus |
| `ubuntu-desktop-session:dbus-a11y-bus-client` | `ubuntu-desktop-a11y:dbus-a11y` | lets the confined session shell call `GetAddress` |
| `ubuntu-desktop-a11y:wayland-client` | `ubuntu-desktop-session:wayland` | the reader's display connection |
| `ubuntu-desktop-a11y:x11` | `ubuntu-desktop-session:x11` | Xwayland display in the greeter and wizard sessions |
| `ubuntu-desktop-a11y:audio-playback` | `pipewire:audio-playback` | speech output |
| `ubuntu-desktop-a11y:desktop-legacy` | `system:desktop-legacy` | stock AT-SPI client rules for the reader |

On a development image the edges can be made manually with the same
`snap connect <plug> <slot>` pairs.

## Enabling and running the reader

The preference authority is the standard GNOME setting
(`org.gnome.desktop.a11y.applications screen-reader-enabled`), stored
in the session's dconf. When it is on, the session's
`gsd-a11y-settings` starts the reader through the image's
`orca.service` adapter (`/snap/bin/ubuntu-desktop-a11y.orca`). In the
first-boot wizard the reader is started with Super+Alt+S instead.

For debugging, the reader also runs directly from inside a desktop
session:

    snap run ubuntu-desktop-a11y.orca

## Build and release

    snapcraft pack

Run it from the repository root; the recipe lives in
`snap/snapcraft.yaml`. The build uses the LXD backend and needs a
version of snapcraft that understands `core26` (CI tracks the edge
channel). The committed version is a working default; CI stamps
`<UTC date>+git<sha>` on the runner before building.

Pushing to `desktop/26` (or running the workflow manually) builds
amd64 on `ubuntu-26.04` and arm64 natively on `ubuntu-26.04-arm`,
normalizes the artifacts to `ubuntu-desktop-a11y.snap` and
`ubuntu-desktop-a11y-arm64.snap`, and replaces both on the rolling
`desktop-26-latest` release, which is where the image build downloads
them from.

## Repository layout

    snap/snapcraft.yaml   recipe: parts, layouts, plugs/slots, apps
    launchers/            app wrappers, speechd supervisor, sem shim
    scripts/              build-time helpers (lockfile source fetcher)
    patches/              carried upstream patches (espeak-ng)
    .github/workflows/    multi-arch build and release workflow

On the `desktop/upstream-stable` branch, `at-spi2-core`, `orca`,
`speech-dispatcher`, `espeak-ng` and `xkeyboard-config` are built from
upstream sources pinned by `upstream/gnome-build-meta.lock.json`. That
directory is staged at build time by `build-snap.sh --source-branch` and
is not committed; the recipe reads it through `scripts/fetch-upstream.py`.

## Packaging notes

The reasoning behind each choice is kept next to the code — in
`snap/snapcraft.yaml` and the `launchers/` headers. What matters when
changing the snap:

- **Stock base.** The base is stock `core26`, deliberately not
  `core26-desktop`. Staging regular debs is normal application-snap
  packaging; the staged closure stays inside this snap's mount
  namespace and does not grow the base.
- **Layouts.** The staged binaries carry absolute paths from their
  Debian packaging (the at-spi2 config and service dirs, the registry
  daemon, speechd's config/modules/locale trees, `espeak-ng-data`, XKB
  data, and an extended `nsswitch.conf` via `bind-file`). Layouts
  re-point those paths inside the snap's namespace; each entry has its
  conflict check recorded in the recipe.
- **Private bus.** `at-spi-bus-launcher` spawns its own `dbus-daemon`
  on the conventional `/run/user/<uid>/at-spi` path and accepts clients
  there. The staged `accessibility.conf` gains
  `<apparmor mode="required"/>`, so the bus refuses to start rather
  than come up unmediated, and the registry activation file carries
  `AssumedAppArmorLabel` so activation checks work.
- **Uid resolution.** The confined bus daemon resolves peers through
  NSS. `core26`'s `nsswitch.conf` lists only `files extrausers`, which
  cannot resolve the wizard's transient uid, so the snap ships an
  extended chain (`systemd` added) and stages `libnss-systemd` as well
  as `libnss-extrausers`.
- **Speech.** The daemon is socket-activated by snapd. Its main process
  is a supervisor that probes the socket and SIGKILLs and respawns a
  wedged server, because `restart-condition: on-failure` can only see a
  server that exits. `espeak-ng` is the explicit default output module;
  `sd_dummy` ships with an `LD_PRELOAD` `sem_open` shim so it survives
  the strict template's snap-scoped `/dev/shm`.
- **Refresh.** Both daemons use `refresh-mode: endure`, so a mid-session
  refresh does not stop the bus or the speech server under running
  applications.

## Known limitations

- The speech-dispatcher launcher points `PULSE_SERVER` at
  `/run/user/<uid>/pulse/native`. It requires PipeWire to bind its
  PulseAudio socket in the host user runtime directory and snapd's Core
  `audio-playback` policy to grant access to that path.
- Exactly one reader snap can hold the reader role. The AppArmor policy
  has no way to express "any label with a reader grant", so third-party
  reader snaps are denied at the shared read surfaces today.
- The snap is image-seeded only. It is not published to the Snap Store,
  so a plain `snap install` is not a supported way to get it.
- Braille hardware output is out of scope: no `brltty` daemon is
  shipped and Orca's braille support is disabled through a compiled
  schema default. A user setting can still re-enable it per session.

## License

GPL-2.0-or-later AND LGPL-2.1-or-later AND BSD-3-Clause, matching the
staged packages.
