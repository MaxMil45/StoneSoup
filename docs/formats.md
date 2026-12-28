# Wire and recording formats

Byte-level specification for the live feed and for recordings. [Using the viewer](https://github.com/MaxMil45/StoneSoup/blob/main/docs/viewer.md) covers the viewer itself. All multi-byte integers and IEEE-754 floats are little-endian unless noted as raw ASCII bytes.

## SS01 binary format

One little-endian message per tick at `ws://127.0.0.1:8765`. Header fields are ASCII `SS01`, `uint32` sequence, `uint32` count (`0 <= n <= 1024`), `float32` simulation seconds (must be finite). Each record occupies 128 bytes, yielding `16 + 128 × 25 = 3,216` bytes for 25 tracks.

### SS01 header (16 bytes)

| Byte offset | Size | Type | Meaning |
|---:|---:|---|---|
| 0 | 4 | ASCII | Magic `SS01` (`53 53 30 31`) |
| 4 | 4 | u32 | Monotonic frame sequence number |
| 8 | 4 | u32 | Track row count `n` (`0 <= n <= 1,024`) |
| 12 | 4 | f32 | Elapsed simulation / scan seconds (finite) |

### SS01 track row (128 bytes, repeated `n` times at offset `16 + 128i`)

| Byte offset | Size | Type | Meaning |
|---:|---:|---|---|
| 0 | 4 | u32 | Track ID (unique within the frame) |
| 4 | 1 | u8 | Filter type (`0` = generic, `1` = EKF, `2` = UKF, `3` = particle; other codes show as `FILTER n`) |
| 5 | 1 | u8 | Flags (bit 0 = high ANIS, bit 1 = coasting with repeated scores and bit 0 clear, bit 2 = no score) |
| 6 | 2 | u16 | Measurement DOF of this row's latest update |
| 8 | 24 | 6 f32 | East, east velocity, north, north velocity, up, up velocity in m and m/s |
| 32 | 84 | 21 f32 | Upper triangle of 6×6 state covariance including diagonal, in row order (`(0,0)..(0,5), (1,1)..(1,5), ..., (5,5)`) |
| 116 | 4 | f32 | Current NIS |
| 120 | 4 | f32 | Average NIS in window (ANIS) |
| 124 | 4 | f32 | Upper bound for that average |

DOF may differ between rows and between frames of one track. The average-NIS and bound fields then cover a window of up to ten updates with DOFs `d1` to `dn`: the average is `sum(NIS)/n` and the bound is the one-sided 95% quantile of chi-square with `d1 + ... + dn` degrees of freedom, divided by `n`. A viewer must therefore use each row's own bound field rather than a stream-wide DOF. The current-NIS limit depends only on the row's DOF.

Bit 2 marks a row without a NIS, such as a particle update with no usable predicted measurement. Its three score fields (current NIS, average NIS and bound) must all be NaN (finite or infinite scores with bit 2 set are rejected), the viewer shows dashes, draws no plot point and raises no alert, and the row does not change the ANIS window. A coasting row for a track that has never had a score has bits 1 and 2 set (`flags = 6`). Scored rows (bit 2 clear) require all three score fields to be finite. Viewers that predate the bit ignore flags they do not know, but they reject the NaN scores, so use matching versions.

The renderer takes rows and columns 0, 2 and 4 of the covariance (upper-triangle indices 0, 2, 4, 11, 13, 18). Each cube spans ±3 in Cholesky coordinates. Forward substitution whitens the ray. The shader integrates a unit-peak Gaussian between the clipped sphere intersections using the error function and converts the integral to opacity. Derivative-based contours mark projected Mahalanobis radii 1 and 2. Translucent volumes use weighted blended order-independent transparency (McGuire and Bavoil): instances accumulate into an rgba16float layer and an r8unorm revealage layer, then one fullscreen pass composites them over the grid. Overlapping volumes therefore blend without depth sorting, though the weights are an approximation. Open the viewer with `?oit=0` to use the older back-to-front sorted blending for comparison.

### Local access and metadata

The producer binds to 127.0.0.1. `frame_server` and `serve_frames` take a `host` argument and raise `ValueError` unless it is loopback: a literal address in 127.0.0.0/8 or `::1`, or `localhost` when every address it resolves to is loopback. `0.0.0.0`, `::`, an empty string and LAN addresses are refused. `monitor()` has no `host` argument and always binds 127.0.0.1. For a remote producer, forward the port, for example `ssh -L 8765:127.0.0.1:8765 user@remote`. WebSocket handshakes and HTTP requests accept HTTP or HTTPS origins on localhost, 127.0.0.1 or [::1] at any port, the hosted viewer origin https://maxmil45.github.io, plus clients without an Origin header. Other origins, and requests with more than one Origin header, receive HTTP 403. A request must also carry exactly one Host header that is localhost (one optional trailing dot), a 127.0.0.0/8 address or [::1], with an optional port from 1 to 65535 and nothing else. A missing, repeated or malformed Host receives HTTP 403. `localhost` is resolved once and the numeric addresses are what the server binds. Repeat `--allow-origin https://viewer.example` for additional exact origins. This browser restriction does not authenticate clients. See [SECURITY.md](https://github.com/MaxMil45/StoneSoup/blob/main/SECURITY.md) for the threat model.

`GET http://127.0.0.1:8765/metadata` returns JSON and echoes an allowed Origin for CORS. Fields include `format_version`, `scenario`, `seed`, `rate_hz`, `tick_count`, `loop_seconds`, `track_count`, `initial_std` (prior standard deviations in state order), `filters` and `producer` (name and version). The `measurement_model` describes linear ENU noise (`noise_std_m`) or radar position (`sensor_enu_m`) and noise (`noise_std`, angles in radians and range in metres). Without a scenario name the header shows "Unnamed tracker", or "Unnamed recording" for a file. The optional `filter_labels` (`{"3": "Bootstrap PF"}`) names a filter code in the inspector and overrides the built-in name for that code. The optional `origin` (`{"lat": 51.47, "lon": -0.4543, "name": "LHR"}`, latitude within 90 and longitude within 180 degrees, `name` optional) places the scene's ENU origin on Earth. The viewer then draws a graticule and an origin marker, and ignores an invalid `origin`. The optional `sensors` list (`[{"position_enu_m": [east, north, up], "name": "optional"}]`, at most 8 entries) marks sensor positions in ENU metres; when it is absent the viewer falls back to `measurement_model.sensor_enu_m`. Invalid entries are skipped, and only the position is drawn, so a missing range, orientation or field of view produces no coverage. A query centre (such as `examples/adsb_live.py`'s) is not a sensor position: supply it as `origin`.

`monitor()` also sends `session_id` (a new string for each run) and, at the end, `status` `finished`. A WebSocket client that adds `?after=-1` first gets the scans so far. One that reconnects adds `?after=<last sequence>&session=<session_id>` and gets those it missed. Without `after` it gets the newest scan and then the live ones. The close reason is `finished`, `stopped` or `failed: <error>`.

The optional `story` object (`{"title": "...", "question": "...", "captions": [{"time": 2.5, "text": "...", "tracker": "a", "track": 3}]}`) adds a short guided reading to a recording or live session. `title` is required and has 1 to 80 characters; without a valid one the whole story is ignored. `question` has at most 200 characters, and an invalid one is shown as empty. `captions` has at most 16 entries (the first 16 valid ones are used). A caption needs a finite `time` of at least 0 in seconds on the frame clock (the transmitted frame time) and `text` of 1 to 280 characters, and captions must be sorted by time (one earlier than the caption before it is dropped, equal times are allowed). `tracker` (`"a"` or `"b"`) and `track` (a non-negative integer track ID, at most 4,294,967,295) are optional; if either is present and invalid, that caption is dropped. Control and line-separator characters are removed from all text and the ends are trimmed, as for labels. Nothing fails: the viewer and the Python writers drop invalid parts and never raise for them. The viewer shows the title and question in a card that can be dismissed, shows the caption for the current frame (the last one at or before it) above the scrubber, and steps with the previous and next caption buttons or the `[` and `]` keys. A step seeks to the first frame at or after the caption's time (the last frame when the recording ends first), selects tracker A or B when `tracker` is given and the recording has two trackers, and selects `track` when it is given. Each caption is also marked on the track lifetime strip. A recording without a story looks as before. Python: `monitor(..., story=...)` sends it in `/metadata`, and `stonesoup_webgpu_codec.pack_recording(packets, metadata, story=...)` stores it in SSR2 metadata; both use `normalize_story`, which returns the validated object or None. A producer that builds the metadata itself (such as the TypeScript `packRecording`) can put a `story` object in it, and the viewer validates it the same way. `tests/fixtures/story_cases.json` holds the shared validation cases that the Python and TypeScript tests both run.

The optional `overlays` list draws lines on the ground plane under the tracks: `[{"kind": "runway", "name": "09L", "points": [[51.4775, -0.4614], [51.4777, -0.4333]]}, {"kind": "road", "points_enu_m": [[0, 0], [120, 40.5]]}]`. `kind` is one of `runway`, `coast`, `road`, `boundary` or `line`. An entry has exactly one list of at least 2 points: `points`, pairs of `[lat, lon]` in degrees (lat in [-90, 90], lon in [-180, 180]), which needs a valid `origin` in the same metadata and is projected with the same WGS-84 formula as the graticule (up is dropped, so the lines lie in z = 0), or `points_enu_m`, pairs of `[east, north]` in metres from the scene origin with magnitude at most 1e7. Every point must be a pair of finite numbers (not strings or booleans). `name` is optional: control characters are removed, it has 1 to 80 characters, and an invalid one is left out without dropping the line. The list has at most 32 entries and 4,096 points in total. Entries are read in order: invalid ones are skipped, the first 32 valid ones are kept, and an entry that would take the total past 4,096 points is skipped. Nothing fails: the viewer and the Python writers skip invalid parts and never raise for them. Runways are drawn thickest and brightest, the coast has its own hue, and roads, boundaries and other lines are thinner; a name is shown at the first point of its line. WebGPU and Canvas 2D draw the same projected vertices. Python: `monitor(..., overlays=...)` sends the list in `/metadata`, validated against `origin=`, and `stonesoup_webgpu_codec.pack_recording(packets, metadata, overlays=...)` stores it in SSR2 metadata, validated against `metadata["origin"]`; both use `normalize_overlays(overlays, origin)`, which returns the list of valid entries. `tests/fixtures/overlay_cases.json` holds the shared validation cases that the Python and TypeScript tests both run. A recording without overlays looks as before. Both renderers also show a distance scale bar in the legend that follows the zoom. Its length is the largest 1, 2 or 5 times a power of ten metres that fits in 120 pixels, measured at the camera target (in the 3D view, along the screen's horizontal direction at the target's distance).

### Comparison and recording formats

Let `S = 16 + 128n` be the size of one bare SS01 frame of `n` rows (`0 <= n <= 1,024`). A single message on the wire is dispatched by its leading magic and exact byte length:

| Variant | Leading magic | Exact total bytes | Layout |
|---|---|---:|---|
| Bare single SS01 | `SS01` | `S` | Header + `n` rows |
| Single SS01 + truth | `SS01` | `S + 24n` | Bare SS01 + `n` truth rows (`6 f32` each; all finite or all NaN) |
| Single SS01 + truth + SM01 | `SS01` | `S + 24n + 24` | Single SS01 + truth + 24-byte `SM01` trailer |
| Paired EKF/UKF + truth | `SS01` | `2S + 24n` | EKF SS01 (`type=1`) + UKF SS01 (`type=2`, matching seq/time/IDs) + `n` finite truth rows |
| Independent trackers | `SSP1` | `12 + len(A) + len(B)` | `SSP1` + `u32 len(A)` + single-variant A + `u32 len(B)` + single-variant B (matching seq/time) |

The original root endpoint remains unchanged. The viewer connects to `ws://127.0.0.1:8765/compare`. One binary message contains an EKF SS01 frame, a matching UKF SS01 frame (filter type 2), then six little-endian float32 truth values per track in the same ID and state order. The total is 7,032 bytes for 25 tracks (`2 × 3,216 + 24 × 25`). The viewer also accepts a single SS01 frame, optionally followed by six little-endian float32 truth values per track in SS01 row and state order (`16 + 128n + 24n` bytes total with truth). Each truth row must be entirely finite or, for unmatched tracks in this single-filter variant only, six NaNs. Both SSR1 and SSR2 store these messages unchanged.

#### SM01 scene trailer (24 bytes, at offset `S + 24n`)

| Byte offset | Size | Type | Meaning |
|---:|---:|---|---|
| 0 | 4 | ASCII | Magic `SM01` (`53 4d 30 31`) |
| 4 | 4 | f32 | GOSPA distance in metres (finite, `>= 0`) |
| 8 | 4 | f32 | Localisation part in metres (finite, `>= 0`) |
| 12 | 4 | f32 | Missed truths (exact integer in `[0, 2^24]`) |
| 16 | 4 | f32 | False tracks (exact integer in `[0, 2^24]`) |
| 20 | 4 | f32 | ID switches since the previous scored scan (exact integer in `[0, 2^24]`) |

GOSPA uses alpha 2, so `distance^p = localisation^p + c^p / 2 × (missed + false)`, where `c` is the cut-off and `p` the order. `monitor()` adds the trailer when it has `truths` and every emitted row in the scan is stamped at the scan time, withholding it on scans that include a between-scan update (see the README's scene metrics option). The viewer recognises it by its length and magic, and a frame without truth cannot carry one. The paired EKF/UKF message never has one, while each tracker's frame inside SSP1 can. Viewers before 0.2.0 reject frames with the trailer as an invalid size. Passing `scene_metrics=False` removes the trailer only, so rows with flag bit 2 and their NaN scores stay.

#### SSP1 two-tracker message

| Byte offset | Size | Type | Meaning |
|---:|---:|---|---|
| 0 | 4 | ASCII | Magic `SSP1` (`53 53 50 31`) |
| 4 | 4 | u32 | Byte length `len(A)` of tracker A's complete single SS01 message |
| 8 | `len(A)` | bytes | Single SS01 message for tracker A (bare, +truth, or +truth+SM01; never paired) |
| `8 + len(A)` | 4 | u32 | Byte length `len(B)` of tracker B's complete single SS01 message |
| `12 + len(A)` | `len(B)` | bytes | Single SS01 message for tracker B (matching sequence and simulation seconds) |

Counts (0 to 1,024 each), IDs and row order are independent. Both recording versions preserve SSP1 unchanged.

#### SSR1 and SSR2 recording containers

Both containers enforce a 32 MiB (`33,554,432`-byte) maximum file size and 1 to 1,600 frames.

| Format | Byte offset | Size | Type | Meaning |
|---|---:|---:|---|---|
| SSR1 | 0 | 4 | ASCII | Magic `SSR1` (`53 53 52 31`) |
| SSR1 | 4 | repeated | `u32 len` + `len` bytes | Length-prefixed wire messages (SS01 variants or SSP1), no metadata |
| SSR2 | 0 | 4 | ASCII | Magic `SSR2` (`53 53 52 32`) |
| SSR2 | 4 | 4 | u32 | Byte length `M` of UTF-8 JSON metadata object (`M <= 65,536`) |
| SSR2 | 8 | `M` | UTF-8 | JSON object (must not be an array or primitive) |
| SSR2 | `8 + M` | repeated | `u32 len` + `len` bytes | Length-prefixed wire messages (SS01 variants or SSP1) |

**Save session** writes SSR2 with available producer fields plus `saved_at` (ISO UTC), `frame_count` and `source` (`live` or `file`).

## Length-ambiguity hazard

Legacy SS01 messages distinguish bare rows (`S`), single-with-truth (`S + 24n`), single-with-truth-and-SM01 (`S + 24n + 24`) and paired (`2S + 24n`) purely by total byte length. Because an appended block has no outer framing, arbitrary trailing bytes can collide with a legal truth suffix length.

Concrete reproduced hazard (pinned in `tests/fixtures/legacy_vectors.json` under `lengthAmbiguityHazard`):

- Start with a bare 1-track SS01 frame (`S = 16 + 128 = 144` bytes, unit covariance, mean `[1, 2, 3, 4, 5, 6]`).
- Append 24 bytes: ASCII `TEST` (`54 45 53 54`), little-endian `u32` length `16` (`10 00 00 00`), and 16 zero bytes.
- Total length is `144 + 24 = 168 = S + 24 × 1`.
- Legacy `decodeSS01` interprets those 24 bytes as a 1-row ground-truth suffix whose first float32 is `0x54534554 ≈ 3.6296 × 10^12`, yielding a finite NEES of `≈ 1.3174 × 10^25` instead of rejecting the trailing block.

Because of this ambiguity, **no future feature may append new bytes directly to a bare SS01 message**. Any future optional blocks must live inside a distinct outer envelope magic (planned separately).

## Hex test vectors

Canonical test vectors are stored in `tests/fixtures/legacy_vectors.json` and verified by both `tests/test_legacy_vectors.py` (via the test-only Python reader reusing `unpack_frame`) and `frontend/frame.test.ts`.

### Bare 1-track SS01 (144 bytes, seq=7, time=1.5 s, id=1, flags=0, dof=3, mean=[1..6], cov=I, nis=2.5)

```text
53533031 07000000 01000000 0000c03f
01000000 01000300 0000803f 00000040 00004040 00008040 0000a040 0000c040
0000803f 00000000 00000000 00000000 00000000 00000000
0000803f 00000000 00000000 00000000 00000000
0000803f 00000000 00000000 00000000
0000803f 00000000 00000000
0000803f 00000000
0000803f
00002040 00002040 4012fa40
```

### SM01 trailer bytes (24 bytes: gospa=102.0, localisation=2.0, missed=1, false=1, switches=0)

```text
534d3031 0000cc42 00000040 0000803f 0000803f 00000000
```

### Length-ambiguity hazard suffix (24 bytes appended to the 144-byte bare SS01 above -> 168 bytes)

```text
54455354 10000000 00000000 00000000 00000000 00000000
```

### Golden recording files

Every future version must continue decoding these five golden recordings to the exact fields pinned in `tests/fixtures/legacy_vectors.json`:

- `examples/turn.ssr` (SSR1, 500 paired EKF/UKF frames, 25 tracks, 3,518,004 bytes)
- `examples/radar.ssr` (SSR2, 800 paired EKF/UKF frames with metadata, 25 tracks, 5,629,334 bytes)
- `examples/compare.ssr` (SSR2, 240 SSP1 frames from two trackers, 620,601 bytes)
- `examples/crossing.ssr` (SSR2, 40 SSX1 frames from two trackers with truth, GOSPA and the `dets` block, from `examples/crossing.py`)
- `tests/fixtures/scene_metrics.ssr` (SSR2, 2 frames with matched/unmatched truth, empty scan and `SM01` trailers)
- `tests/fixtures/no_score.ssr` (SSR2, 2 frames with flag bit 2 NaN-score rows and `flags=6` coasting+unscored row)

## Compatibility policy

1. **Frozen legacy layouts:** SS01, paired EKF/UKF, SM01, SSP1, SSR1 and SSR2 byte layouts and the five golden recordings above are frozen. Existing producers and recordings must keep decoding without re-recording.
2. **Pinned demo hashes:** the two linear demo packet SHA-256 digests in `tests/test_packets.py` are invariants; a hash change must be investigated rather than repinned.
3. **Strict length validation:** legacy decoders match exact frame lengths and reject unknown trailing bytes (subject to the documented 24-byte hazard on bare SS01). New optional data requires a distinct outer envelope magic and a bumped `format_version` in `/metadata` when opt-in streams use it.
4. **Cross-language verification:** every vector in `tests/fixtures/legacy_vectors.json` is tested in both Python (`tests/test_legacy_vectors.py`) and TypeScript (`frontend/frame.test.ts`).

## SSX1 opt-in envelope

Use `monitor(..., extensions=True)` to advertise format_version 2 and wrap each endpoint independently. By default `monitor()` sends bare messages with format_version 1, wrapping scans that carry a likely cause or need DIMS for a 4-dimensional state or truth with `truths`. It advertises version 2 from the first wrapped scan. Decode each message by its magic. `extensions=False` never wraps. Root carries A only and /compare wraps the entire SSP1. The 12-byte header is ASCII SSX1, little-endian u32 version 1, u32 legacy byte count. One unchanged SS01 (including any SM01) or SSP1 follows. Then zero to 32 blocks each have a four-character ASCII alphanumeric tag starting with a letter, little-endian u32 payload size and exactly that many bytes. Uppercase initial means required. Unknown required tags and versions fail with an upgrade notice. Lowercase initial tags are optional and retained verbatim. Reject repeats, truncation, nesting and total sizes over 1 MiB. No metadata is required. SSR1 still has none. Python entry points are `stonesoup_webgpu.envelope.envelope` and `stonesoup_webgpu.reader.decode_message`.

### diag

Optional live diagnosis, sent only when a cause is suggested on at least one side. One byte per track in SS01 row order, A then B for SSP1. Codes are 0 (unclear), 1 (left turn), 2 (right turn), 3 (shared sensor offset), 4 (noise too low), 5 (shared bearing offset), 6 (shared range offset) and 7 (clock offset). A viewer from before codes 5 to 7 shows them as unclear. The viewer uses a code only on a high ANIS alert. Missing and unknown codes mean unclear. A wrong block length fails the frame. Signed measurements and sensor IDs are not sent in this block.

### near

Optional live gate evidence, sent only when at least one coasting row has it. One little-endian `f32` per track in SS01 row order, A then B for SSP1: the Mahalanobis distance (in standard deviations) between the prediction and the closest detection that no older track used, or NaN. A wrong block length fails the frame.

### dets

Optional (lowercase tag, so older viewers keep it verbatim). `monitor(..., extensions=True, detections=True)` sends one per scan: the detections the tracker read, once. Little-endian: `u32 n` (at most 4,096), `u8 sides` (1, or 2 on the comparison endpoint; the root endpoint carries tracker A only), `u8 flags` (bit 0: more detections existed than were sent; other bits must be 0), `u16` zero, `n` rows of three `f32` (east, north, up in metres), then `sides × n` `u32` track IDs. A detection's ID is its index in the scan, in a repeatable order (sorted by measured value). A position coordinate is NaN where the detection does not determine it: a bearing-range model on a plane has no height, a bearing-only detection has none of the three, and a detection with no measurement model has none. Infinite values are rejected. A link is the ID of the emitted track that used the detection at the scan time, or `0xFFFFFFFF`. Each side's links must name tracks in that side's own rows, and the IDs of different trackers are unrelated. An unlinked detection does not prove clutter: the tracker may have gated it or held it for initiation. The block size must be exactly `8 + 12n + 4·sides·n`; any other length, a wrong number of sides, a reserved bit or a link to an unknown track fails the frame with `Invalid dets …`. Python and TypeScript decoders (`Frame.detections`) share `tests/fixtures/detections_vectors.json` and the seeded crossing in `tests/fixtures/crossing.ssr`. Option off: the stream is byte for byte what it was. The viewer's **Detections** toggle draws the block: a diamond and a line to the track where the shown tracker used a detection, an X where it did not, at most 1,024 per scan, and a detection without a height on the ground plane.

### DIMS

Required when present. Concatenate rows in wire order (A then B or EKF then UKF). Each row carries u8 original estimate dimension (4 or 6), u8 original truth dimension (0 absent, 4 or 6), and little-endian float64 diagonal covariance jitter. No padding. Measurement DOF remains in SS01. Matching 4D rows use the leading four components. Exclude mismatches and unmatched rows. A singular matched covariance makes the ensemble score unavailable. Divide chi-square quantiles at the summed dimensions by the valid match count. Bounds assume independent Gaussian errors. Association gates bias the sample, regularised particle scores are approximate, and legacy rows use illustrative 6D bounds.
