# Roadmap

Four releases are out (0.1.0, 0.2.0, 0.3.0 and 0.4.0). The [changelog](../CHANGELOG.md) says what each one added, and its `[Unreleased]` section what is on `main` and not released yet.

## Known gaps

- **Fix checks rest on simulated data.** `try_fix()` has not been measured on real recordings with a known fault, because none are at hand. [Monitoring a Stone Soup tracker](monitor.md) has the figures and the faults it misses most: small offsets, one target with a shared offset, and slow turns.
- **Untested browsers.** Firefox, Safari and Chrome on Android have not been tried, and phone layouts only in desktop Chrome with touch emulation. A report of what you see there helps, also when everything works.

## Not planned without a real use for it

- **Four trackers side by side.** It needs a new wire format, a larger memory budget and another layout. Two can be compared today. Open an issue if you have a real case with more.
- **A public address or tokens in the link.** Tokens in an address end up in logs. Forward the port over SSH instead, as [SECURITY.md](../SECURITY.md) shows.
- **A ROS 2 node.** The message type, the coordinate frame and the order of the covariance would have to be agreed first.
- **Reports with pictures from the command line.** That would need a browser on the machine. **Save HTML report** in the viewer makes one.

Something missing? [Open an issue](https://github.com/MaxMil45/StoneSoup/issues/new/choose).
