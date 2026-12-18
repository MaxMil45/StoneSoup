# Wire and recording formats

Byte layouts for the live feed and for recordings. The [README](https://github.com/MaxMil45/StoneSoup/blob/main/README.md) covers using the viewer.

## SS01 binary format

One little-endian message per tick at ws://127.0.0.1:8765. Header fields are ASCII SS01, uint32 sequence, uint32 count, float32 simulation seconds. Each record occupies 128 bytes, yielding 3,216 bytes for 25 tracks.

| Byte offset | Type | Meaning |
|---|---|---|
| 0 | u32 | Track ID |
| 4 | u8 | Filter type (1 = EKF) |
| 5 | u8 | Flags (bit 0 = high ANIS, bit 1 = coasting with repeated scores and bit 0 clear, bit 2 = no score) |
| 6 | u16 | Measurement DOF of this row's latest update |
| 8 | 6 f32 | East, east velocity, north, north velocity, up, up velocity in m and m/s |
| 32 | 21 f32 | Upper triangle including diagonal in row order |
| 116 | f32 | Current NIS |
| 120 | f32 | Average NIS in window |
| 124 | f32 | Upper bound for that average |

DOF may differ between rows and between frames of one track. The average-NIS and bound fields then cover a window of up to ten updates with DOFs d1 to dn: the average is sum(NIS)/n and the bound is the one-sided 95% quantile of chi-square with d1 + ... + dn degrees of freedom, divided by n. A viewer must therefore use each row's own bound field rather than a stream-wide DOF. The current-NIS limit depends only on the row's DOF.

Bit 2 marks a row without a NIS, such as a particle update with no usable predicted measurement. Its three score fields (current NIS, average NIS and bound) are NaN, the viewer shows dashes, draws no plot point and raises no alert, and the row does not change the ANIS window. A coasting row for a track that has never had a score has bits 1 and 2 set. NaN is accepted in those three fields only when bit 2 is set. Viewers that predate the bit ignore flags they do not know, but they reject the NaN scores, so use matching versions.

The renderer takes rows and columns 0, 2 and 4 of the covariance. Each cube spans ±3 in Cholesky coordinates. Forward substitution whitens the ray. The shader integrates a unit-peak Gaussian between the clipped sphere intersections using the error function and converts the integral to opacity. Derivative-based contours mark projected Mahalanobis radii 1 and 2. Translucent volumes use weighted blended order-independent transparency (McGuire and Bavoil): instances accumulate into an rgba16float layer and an r8unorm revealage layer, then one fullscreen pass composites them over the grid. Overlapping volumes therefore blend without depth sorting, though the weights are an approximation. Open the viewer with `?oit=0` to use the older back-to-front sorted blending for comparison.

### Local access and metadata

The producer binds to 127.0.0.1. `frame_server` and `serve_frames` take a `host` argument and raise `ValueError` unless it is loopback: a literal address in 127.0.0.0/8 or `::1`, or `localhost` when every address it resolves to is loopback. `0.0.0.0`, `::`, an empty string and LAN addresses are refused. `monitor()` has no `host` argument and always binds 127.0.0.1. For a remote producer, forward the port, for example `ssh -L 8765:127.0.0.1:8765 user@remote`. WebSocket handshakes and HTTP requests accept HTTP or HTTPS origins on localhost, 127.0.0.1 or [::1] at any port, the hosted viewer origin https://maxmil45.github.io, plus clients without an Origin header. Other origins, and requests with more than one Origin header, receive HTTP 403. A request must also carry exactly one Host header that is localhost (one optional trailing dot), a 127.0.0.0/8 address or [::1], with an optional port from 1 to 65535 and nothing else. A missing, repeated or malformed Host receives HTTP 403. `localhost` is resolved once and the numeric addresses are what the server binds. Repeat `--allow-origin https://viewer.example` for additional exact origins. This browser restriction does not authenticate clients. See [SECURITY.md](https://github.com/MaxMil45/StoneSoup/blob/main/SECURITY.md) for the threat model.

`GET http://127.0.0.1:8765/metadata` returns JSON and echoes an allowed Origin for CORS. Fields include `format_version`, `scenario`, `seed`, `rate_hz`, `tick_count`, `loop_seconds`, `track_count`, `initial_std` (prior standard deviations in state order), `filters` and `producer` (name and version). The `measurement_model` describes linear ENU noise (`noise_std_m`) or radar position (`sensor_enu_m`) and noise (`noise_std`, angles in radians and range in metres). The header shows UNKNOWN SOURCE when scenario metadata is unavailable. The optional `origin` (`{"lat": 51.47, "lon": -0.4543, "name": "LHR"}`, latitude within 90 and longitude within 180 degrees, `name` optional) places the scene's ENU origin on Earth. The viewer then draws a graticule and an origin marker, and ignores an invalid `origin`.

### Comparison and recording formats

The original root endpoint remains unchanged. The viewer connects to `ws://127.0.0.1:8765/compare`. One binary message contains an EKF SS01 frame, a matching UKF SS01 frame (filter type 2), then six little-endian float32 truth values per track in the same ID and state order. The total is 7,032 bytes for 25 tracks. The viewer also accepts a single SS01 frame, optionally followed by six little-endian float32 truth values per track in SS01 row and state order (`16 + 128n + 24n` bytes total with truth). Each truth row must be entirely finite or, for unmatched tracks in this single-filter variant only, six NaNs. Both SSR1 and SSR2 store these messages unchanged.

A single SS01 frame with truth may end with a 24-byte scene trailer: ASCII SM01, then five little-endian float32 values: GOSPA distance in metres, its localisation part in metres, missed truths, false tracks and ID switches since the previous scored scan (`16 + 152n + 24` bytes total). The counts are whole numbers. GOSPA uses alpha 2, so distance^p = localisation^p + c^p / 2 × (missed + false), where c is the cut-off and p the order. `monitor()` adds the trailer when it has `truths` and every emitted row in the scan is stamped at the scan time, withholding it on scans that include a between-scan update (see the README's scene metrics option). The viewer recognises it by its length and magic, and a frame without truth cannot carry one. The paired EKF/UKF message never has one, while each tracker's frame inside SSP1 can. Viewers before 0.2.0 reject frames with the trailer as an invalid size. Passing `scene_metrics=False` removes the trailer only, so rows with flag bit 2 and their NaN scores stay.

For independent trackers the message starts with ASCII SSP1 followed by a little-endian uint32 byte length and the complete single SS01 message for A, then another little-endian uint32 byte length and the complete single SS01 message for B. Each length includes that tracker's optional truth suffix. Sequence and simulation seconds must agree. Counts (0 to 1,024 each), IDs and row order are independent. Both recording versions preserve SSP1 unchanged.

An SSR1 recording starts with the four ASCII bytes SSR1, followed by repeated little-endian uint32 payload lengths and their corresponding binary messages. The viewer still reads SSR1, including turn.ssr.

**Save session** writes ASCII SSR2, a little-endian uint32 metadata byte length, a UTF-8 JSON object (up to 64 KiB), then the same length-prefixed messages as SSR1. Metadata includes available producer fields plus `saved_at` (ISO UTC), `frame_count` and `source` (live or file).
