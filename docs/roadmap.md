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

## Readiness review · 30 December 2026

**9/10** across core usefulness (3/3), reliability evidence (2.5/3), ease of use (1.5/2) and release readiness (2/2).

The replay tools and simulated fault studies are strong. The reliability of suggested fixes on recorded tracks remains uncertain.

- [ ] Build a small consented replay set with independently documented faults and clean controls. Include a subtle offset and a slow turn. Freeze expected outcomes before running `try_fix()`.
- [ ] Publish counts of correct fixes, harmful changes and abstentions by fault, including clean controls. Keep recordings private where required and label simulation results separately.

### Audit saved recommendations

Before testing, write down independent fault labels in a local manifest such as
`[{"file":"trial.ssr","source":"recorded","expected":"offset"}]`. Use
`clean` for controls and `simulated` for generated inputs. Save each paired
SSR2 replay with its completed fix result. From an installed checkout run
`python -m scripts.audit_recordings path/to/manifest.json`. Paths are relative
to the manifest. Only aggregate counts are printed. For confirmed recommendations the NIS
ratio is compared with its reference value of one. A larger absolute deviation
is counted separately, even if the fault label was correct. Missing values
remain unavailable. Position error is assessed separately by comparing summed squared distances
on unique truth positions shared at the same instant. Counts show matched
positions and ambiguous or one-sided positions. Missing truth is never scored
as zero error. Check changes in missed tracks separately. Correct attribution does
not establish that a fix improved the track. Check residuals independently
before applying any change.

## What would earn 10/10

A tracker operator can decide when a suggested correction is worth applying and reproduce the evidence offline.

- [ ] **Core usefulness (3 points)** — Pair each candidate fix with the original track, units, affected interval and before/after residuals. Preserve the raw recording so a comparison can always be reversed.
- [ ] **Reliability evidence (3 points)** — Use the recorded cases above alongside the existing simulations. Define harmful change before scoring, publish denominators and investigate each confident recommendation that worsens the known error.
- [ ] **Ease of use (2 points)** — Open one exported replay offline in Firefox, Safari and Android Chrome. Document actual GPU support and verify unsupported devices get an explanation and a usable alternative for inspecting results.
- [ ] **Release readiness (2 points)** — Install the built wheel in a clean environment. Export a notebook replay and check frame count, timestamps and track IDs against the source. Store the compatibility table with the release.

Reassess from 9/10 against the four categories above. Keep credit for existing evidence. For each completed check, record the build, environment, expected and observed result, and a link to the test or anonymised notes. Reserve full marks for demonstrated results with no unresolved critical failures in the supported workflow.

## Critical review · 30 December 2026

Drag-and-drop replay loading (`frontend/session.ts:114-117`), the hosted viewer, sample gallery, and a "2D FALLBACK" badge (hidden on small screens) already exist.

- **ADD (`partial`):** Label unvalidated `try_fix()` outputs explicitly as *tested on simulated data only*.
- **CUT:** Avoid expanding mobile GPU compatibility docs until users ask.
- **Real-world run:** Collect and score one consented real recording via `scripts.audit_recordings`, reporting NIS deviation, position error, and missed tracks separately from fault-label accuracy.
