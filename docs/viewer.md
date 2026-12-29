# Using the viewer

Every control and readout, sharing, offline use, and how the scores are computed. Press `?` in the viewer for the keyboard shortcuts.

## Open the viewer

**Open the viewer:** https://maxmil45.github.io/StoneSoup/ (3D in Chrome or Edge, and a top-down 2D view in browsers without WebGPU or with `?renderer=2d`). Pick a recording from **Samples** or drop an `.ssr` file onto the page. Nothing is uploaded.

Without link parameters the viewer opens with a short introduction to one overconfident tracker. **Skip intro** or Esc leaves it, **Intro** in the header or `?tour` plays it again, and links with parameters go straight to what they name. If a tracker is already running on this computer and the browser may reach it, the viewer shows that instead.

## Share a session as a link

Put the `.ssr` anywhere served over HTTPS with CORS, such as a file in a GitHub repo, and add it as `?recording=`. For example, this link opens the radar sample: [maxmil45.github.io/StoneSoup/?recording=…radar.ssr](https://maxmil45.github.io/StoneSoup/?recording=https%3A%2F%2Fraw.githubusercontent.com%2FMaxMil45%2FStoneSoup%2Fmain%2Fexamples%2Fradar.ssr). The recording is fetched by the viewer's browser and nothing is uploaded.

## Opening and saving

**Save session** captures the whole buffered review window including both filters and truth when available. Opening a file pauses at its first frame. Play advances using the recording's timestamp deltas at the chosen speed (default `1×`, up to `10×`) and stops at the end. Live data continues buffering separately. **Live** switches back when connected. Files stay local. The viewer accepts up to 1,600 frames and 32 MiB, whichever comes first (255 frames at 1,024 tracks), and rejects a larger file whole.

Install the hosted viewer from the browser menu where supported. Once the service worker has installed, reopen the project root offline and use **Open session** for a local recording. Only the application shell is precached. Samples and shared links require a connection. Close all viewer tabs to activate a waiting update. The bundled Python server does not install a worker.

## Review a track

- Each track is drawn as the Gaussian its filter reports: a shell at 2 sigma whose size, shape and direction are the covariance's, never scaled, with the 1 sigma shell inside and a glow that ends at 3 sigma. An alerting volume is orange and banded. The four brackets around it are a marker, at least 15 pixels from the centre and outside 3 sigma, and say nothing about the covariance. With up to 64 tracks the ring on the ground is the same covariance seen from above.
- When a covariance volume is too small to see, a diamond marks the track and a short tick shows its horizontal heading. **Labels** shows track names where they fit and starts on for sources with labels and up to 80 tracks.
- **Fit view** frames the current estimates and visible truth positions. The grid spacing follows zoom. Sources other than `linear` and `radar` fit once on the first non-empty frame unless you have moved the camera, and a live source with a single track is also followed from there.
- The trend plot shows **ANIS** and its upper bound over the last 100 scans at most, without a gap in the sequence. The times at both ends say how long that is. The line under it gives the value now and the highest one. With matched truth in the window, choose **NEES** for the 95% band or **Error** for 3D position error in metres. The other filter appears faintly in paired EKF/UKF sessions. Independent trackers show only the selected tracker.
- **Follow** centers the camera on the selected estimate. Pan to release the camera or use **Reset view** for the full grid.
- **Trail** shows up to the last 240 contiguous estimated position changes and reports its elapsed duration in the bottom readout alongside any lost-frame count. The white dashed line projects the current velocity three seconds forward. Neither is ground truth. The trail stops at sequence breaks.
- Below the scrubber, the first strip shows the selected track, dashed coasts and alert peaks. The second shows scene-wide ID switches without assigning them to a track. Click an alert's diamond to go to its peak. Click a strip or focus it and use Left, Right, Home or End. Each tracker has its own history.
- Amber timeline marks show the highest ANIS in each uninterrupted run of alerts for the selected track. Use the chevrons to jump between peaks. The arrow keys step one frame at a time when the slider and selector are unfocused, and the playback speed menu scales replay from `0.25×` to `10×`.
- Scrub to pause. Play resumes from the cursor. When the live buffer (up to 80 seconds) would overwrite a paused or replaying window, the viewer preserves that window until you click **Live**. Playback stops at the end of a preserved window, and Play at the end of a recording or of a finished run starts it again.
- **Export track CSV** downloads the selected track's entire review window, including sequence, simulation time, state, scores, threshold and alert flag. In loop mode the simulation clock and sequence restart every 40 seconds.

## Plain-English readouts and stories

The inspector opens with a verdict on the selected track. It uses the same flags and bounds as the numbers, in this order:

| Verdict | When |
|---|---|
| Predicting blind | the track is coasting |
| Don't trust this track | its ANIS is above the bound (the alert) |
| Wrong, but no alert yet | with truth, its NEES is above the upper 95% bound |
| Can't be judged | the update carries no score |
| Cautious | with truth, its NEES is below the lower 95% bound |
| Looks consistent | none of these |

The bars under it show the ANIS against its limit and, with truth, the 2 sigma the filter claims along its widest axis against its real 3D error. A line of words gives the reason: a track that is coasting shows "no measurement: predicting"; one above its ANIS bound (the alert) shows "overconfident: measurements fall outside the predicted uncertainty"; with truth, a NEES above the upper 95% bound shows "error larger than the filter believes" and one below the lower bound shows "conservative: uncertainty larger than the error". A nominal track shows "measurements land where the filter expects them", and an unscored one "this update has no usable measurement score".

A recording or live session can carry a `story` in its metadata: a title, a question and up to 16 captions pinned to times. The viewer shows the title and question in a card you can dismiss, the caption for the current time above the scrubber with previous and next buttons (keys `[` and `]`) that seek the frame and pick the tracker and track a caption names, and a mark for each caption on the track lifetime strip. Pass `story=` to `monitor()` or `pack_recording()`. The fields and limits are in [docs/formats.md](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md#local-access-and-metadata).

A recording or live session can also carry `overlays` in its metadata: ground-plane lines for runways, coast, roads, boundaries or other lines (at most 32 entries and 4,096 points), given as `[lat, lon]` points (with an `origin`) or `points_enu_m` in metres. Both renderers draw them under the tracks, styled by kind, and show a distance scale bar that follows the zoom. Pass `overlays=` to `monitor()` or `pack_recording()`. The fields and limits are in [docs/formats.md](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md#local-access-and-metadata).

## State consistency

When truth is present, the inspector shows the selected filter's instantaneous normalized estimation error squared (NEES). For six-component state error e and posterior covariance P = LL^T, solve Ly = e and compute y^T y. The viewer uses float64 arithmetic on float32 states, truth and packed covariance. A non-positive-definite full covariance makes the score and corresponding ensemble mean unavailable. CSV appends `nees_ekf` and `nees_ukf` for the selected track, leaving unavailable values blank.

`monitor()` sends the original dimensions (in SSX1) for scans with truth and a 2D state, and for every scan with `extensions=True`. NEES uses the matching 4D or 6D state subspace. Mismatched dimensions are excluded. Ensemble limits divide chi-square quantiles for the summed state dimensions by the number of scored matches. A singular matched covariance makes the ensemble mean unavailable. Gating biases the sample and particle regularisation changes its interpretation. See [extension details](formats.md#dims).

For 6D Gaussian errors the two-sided 95% reference interval is [1.237, 14.449] for one track. ANEES averages NEES across N independent tracks at one tick. Its limits are the 2.5% and 97.5% chi-square quantiles with 6N degrees of freedom divided by N. The inspector includes T-01, whose unmodelled turn inflates ANEES after 15 s. The linear demo starts exactly at truth and omits truth process noise, so its scores are illustrative. Unlike ideal white innovations used for ANIS, successive state errors are correlated. A chi-square bound treating a time window of NEES values as independent would be invalid.
