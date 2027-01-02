# Guided examples

Each link opens the viewer at one moment of a sample recording. An alert means that a track's measurements keep landing further out than its tracker says they should (ANIS above its limit). NEES compares the claimed uncertainty with the true error, where the truth is known.

Three to start with:

- [A target turns and the tracker expects it to go straight](../?recording=samples/manoeuvre.ssr&frame=67&tracker=a): the moment of its first alert.
- [A bug in the timestamps](../?recording=samples/latency.ssr&frame=92&tracker=a): every scan is stamped a little late, and the alert finds it.
- [A real aircraft turning towards Heathrow](../?recording=samples/approach.ssr&frame=25&tracker=a): the largest surprise in the recording's turns.

For a runnable end-to-end walkthrough on real ships and aircraft with `score()`, `try_fix()`, `show(tracks)` and `show(fix)`, see [examples/notebook.ipynb](https://github.com/MaxMil45/StoneSoup/blob/main/examples/notebook.ipynb) and [examples/semi_real.py](https://github.com/MaxMil45/StoneSoup/blob/main/examples/semi_real.py).

## All the examples

1. [A linear model and an unmodelled turn](#1-a-linear-model-and-an-unmodelled-turn)
2. [Radar convergence: EKF against UKF](#2-radar-convergence-ekf-against-ukf)
3. [Two trackers on one detector](#3-two-trackers-on-one-detector)
4. [A seeded crossing: step through the associations](#4-a-seeded-crossing-step-through-the-associations)
5. [A turn the model does not expect](#5-a-turn-the-model-does-not-expect)
6. [Find the bug: late timestamps](#6-find-the-bug-late-timestamps)
7. [GPS dropout: predicting blind](#7-gps-dropout-predicting-blind)
8. [Real aircraft near Heathrow](#8-real-aircraft-near-heathrow)
9. [Real ships in New York harbour](#9-real-ships-in-new-york-harbour)

## 1. A linear model and an unmodelled turn

`turn.ssr` has 500 frames of 25 tracks. On this linear model the EKF and the UKF report the same alert count and mean NEES at every frame. The mean NEES peaks at 37.37 at 15.00 s, with 0 alerting tracks on ANIS, in both filters: a large position error need not trigger the innovation alert.

- [Peak mean NEES, 15.00 s (frame 300), tracker A](../?recording=samples/turn.ssr&frame=300&tracker=a) and [the same frame, tracker B](../?recording=samples/turn.ssr&frame=300&tracker=b)

## 2. Radar convergence: EKF against UKF

`radar.ssr` tracks 25 targets from one radar at (2200, 400, 0) m with a bearing, elevation and range model. The filters start apart and approach each other. Link text names the EKF; the UKF link opens the same frame on the other filter.

- [0.20 s (frame 4), tracker A](../?recording=samples/radar.ssr&frame=4&tracker=a): EKF mean NEES 46.70 with 6 alerting tracks; [UKF, tracker B](../?recording=samples/radar.ssr&frame=4&tracker=b) 6.09 with 0.
- [10.00 s (frame 200), tracker A](../?recording=samples/radar.ssr&frame=200&tracker=a): EKF mean NEES 8.20 with 1 alerting track; [UKF, tracker B](../?recording=samples/radar.ssr&frame=200&tracker=b) 5.21 with 1.
- [39.95 s (frame 799), tracker A](../?recording=samples/radar.ssr&frame=799&tracker=a): EKF mean NEES 9.36 with 3 alerting tracks; [UKF, tracker B](../?recording=samples/radar.ssr&frame=799&tracker=b) 9.26 with 3.

## 3. Two trackers on one detector

`compare.ssr` runs a nominal tracker and a second with much larger process noise (`examples/compare_trackers.py`) on the same 240 scans. The second inflates its uncertainty, which lowers NEES and its alert count. They differ most in alerts at 4.70 s (frame 94): nominal 2 alerting tracks with mean NEES 4.72, high-Q 0 with 2.25.

- [Nominal at 4.70 s (frame 94), tracker A](../?recording=samples/compare.ssr&frame=94&tracker=a)
- [High Q at the same frame, tracker B](../?recording=samples/compare.ssr&frame=94&tracker=b)

## 4. A seeded crossing: step through the associations

`crossing.ssr` (40 scans at 0.5 s, from `examples/crossing.py`, seed 7) has two targets that pass 10 m apart at 5 s, two clutter points per scan, and truth 1 undetected for four scans. Tracker A uses a wide gate and tracker B a tight gate with more process noise, so they use different detections. GOSPA uses a 30 m cut-off.

Open a link and use the left and right arrow keys to step. The detections are shown from the start, and the **Detections** button hides them: a green diamond with a line to a track marks a detection that tracker used, and an orange X a detection it did not use (an unused detection is not necessarily clutter). **Wide gate** and **Tight gate** in the inspector switch the tracker. GOSPA looks at positions against truth and the alert flag at innovation statistics, so they can disagree, and the list below picks frames where they do.

- [2.50 s (frame 5), tracker B](../?recording=samples/crossing.ssr&frame=5&tracker=b): GOSPA at least 40 m and no alert. GOSPA 44.2 m, 0 missed, 2 false, 0 ID switches, 0 alerting, 4 of 4 detections used.
- [3.50 s (frame 7), tracker A](../?recording=samples/crossing.ssr&frame=7&tracker=a): GOSPA at least 40 m and no alert. GOSPA 44.3 m, 0 missed, 2 false, 0 ID switches, 0 alerting, 4 of 4 detections used.
- [9.50 s (frame 19), tracker A](../?recording=samples/crossing.ssr&frame=19&tracker=a): The detector first misses truth 1 (the run lasts four scans). GOSPA 20.9 m, 1 missed, 0 false, 0 ID switches, 0 alerting, 1 of 3 detections used.
- [10.00 s (frame 20), tracker B](../?recording=samples/crossing.ssr&frame=20&tracker=b): GOSPA at least 40 m and no alert. GOSPA 42.7 m, 1 missed, 1 false, 0 ID switches, 0 alerting, 2 of 3 detections used.
- [12.00 s (frame 24), tracker A](../?recording=samples/crossing.ssr&frame=24&tracker=a): ID switch: a truth is now followed by a different track. GOSPA 28.0 m, 0 missed, 1 false, 1 ID switches, 2 alerting, 3 of 4 detections used.
- [12.50 s (frame 25), tracker B](../?recording=samples/crossing.ssr&frame=25&tracker=b): ID switch: a truth is now followed by a different track. GOSPA 22.6 m, 0 missed, 0 false, 1 ID switches, 0 alerting, 2 of 4 detections used.
- [17.00 s (frame 34), tracker A](../?recording=samples/crossing.ssr&frame=34&tracker=a): Alert while GOSPA is at most 20 m. GOSPA 18.9 m, 0 missed, 0 false, 0 ID switches, 1 alerting, 2 of 4 detections used.
- [17.50 s (frame 35), tracker A](../?recording=samples/crossing.ssr&frame=35&tracker=a): Alert while GOSPA is at most 20 m. GOSPA 15.4 m, 0 missed, 0 false, 0 ID switches, 1 alerting, 2 of 4 detections used.

## 5. A turn the model does not expect

`manoeuvre.ssr` (180 scans at 0.5 s, from `examples/manoeuvre.py`, seed 11) has 3 targets that fly straight at 100 m/s, turn left at 3 degrees per second from 30 s to 60 s, then fly straight again. Both trackers read the same detections. Tracker A ("Constant velocity") assumes targets keep their velocity (acceleration noise 0.05). Tracker B ("Turn-aware") is the same filter with acceleration noise 25, so it allows for a change of velocity. It is not an IMM or a constant-turn filter, which the viewer's one-Gaussian track format cannot carry.

Between 30 s and 60 s tracker A has 132 alerting track-scans and tracker B 20. The mean NEES over those scans is 1873 for A and 4.9 for B, and it is inside the 95% interval for the scan's track count in 2 of 58 scans for A and 58 of 61 for B. A first alerts at 33.5 s (1 of 3 tracks, mean NEES 1167 against an upper bound of 10.5); B at that scan has 0 alerting and mean NEES 8.9. A's last alert is at 80.5 s.

- [Turn starts, 30.00 s (frame 60), tracker A](../?recording=samples/manoeuvre.ssr&frame=60&tracker=a)
- [A's first alert, 33.50 s (frame 67), tracker A](../?recording=samples/manoeuvre.ssr&frame=67&tracker=a) and [the same scan, tracker B](../?recording=samples/manoeuvre.ssr&frame=67&tracker=b)
- [A's highest mean NEES, 60.00 s (frame 120), tracker A](../?recording=samples/manoeuvre.ssr&frame=120&tracker=a) and [the same scan, tracker B](../?recording=samples/manoeuvre.ssr&frame=120&tracker=b)

## 6. Find the bug: late timestamps

`latency.ssr` (240 scans about 0.5 s apart, from `examples/latency.py`, seed 21) has 3 targets that fly straight at 30 m/s, speed up to 200 m/s over 30 s while turning left at 1 degree per second, slow down while turning back, and fly straight again. The sensor delivers each scan 200 ms after it measured it, give or take up to 100 ms. Both trackers are the same filter (acceleration noise 6) on the same detections. Tracker A ("Arrival time (bug)") stamps each scan with its arrival time. Tracker B ("Measurement time (fixed)") updates at the time the scan was measured and reports its tracks at the arrival time. Truth is compared at the arrival time.

On the straight legs (after the first 10 s) neither tracker raises an alert, and their mean position errors are 6.1 m for A and 2.8 m for B, 3.3 m apart. In the delay's 0.2 s a target at 30 m/s moves 6 m. While the targets manoeuvre (30 s to 90 s) A has 107 alerting track-scans and B 0, over the whole recording 107 and 0. The mean position error is 24.4 m for A and 13.0 m for B, and the mean NEES 61 and 13. The picture is 9 km across, so A's worst scan-mean error of 56 m is under 1% of it. A first alerts at 46.0 s.

A delay of exactly 200 ms on every scan would not make A alert: A would be tracking the true path shifted in time, which is as predictable as the true path, so its NIS would match B's and only its distance from truth would show it. The timing jitter is what makes A's measurements disagree with its predictions, and the disagreement grows with speed. `tests/test_latency.py` checks both.

- [Straight leg, 29.52 s (frame 59), tracker A](../?recording=samples/latency.ssr&frame=59&tracker=a) and [the same scan, tracker B](../?recording=samples/latency.ssr&frame=59&tracker=b)
- [Speed-up starts, 30.02 s (frame 60), tracker A](../?recording=samples/latency.ssr&frame=60&tracker=a)
- [A's first alert, 45.96 s (frame 92), tracker A](../?recording=samples/latency.ssr&frame=92&tracker=a) and [the same scan, tracker B](../?recording=samples/latency.ssr&frame=92&tracker=b)
- [A's largest mean error, 56.63 s (frame 113, 56 m against B's 16 m), tracker A](../?recording=samples/latency.ssr&frame=113&tracker=a) and [the same scan, tracker B](../?recording=samples/latency.ssr&frame=113&tracker=b)

## 7. GPS dropout: predicting blind

`dropout.ssr` (112 scans 0.5 s apart, from `examples/dropout.py`, seed 31) has 2 vehicles that drive at 15 m/s along a road drawn as an overlay, the second 8 s behind the first. A GNSS-like sensor reports each position with 4 m noise on each axis. A tunnel covers 225 m of the road, so a vehicle inside it is not detected for 15 s, and the road runs straight for 75 m, turns left through 90 degrees (radius 60 m) and runs straight again inside it. Both trackers are the same filter (constant velocity, acceleration noise 8) on the same detections, and they differ only in when they delete a track: tracker A ("Deletes after 3 s") after 3 s without a detection and tracker B ("Coasts through gaps") after 30 s.

Over the recording A has 2 ID switches and B 0. A deletes the first vehicle's track at 23.5 s and starts a new one, T-03, at 36 s after 3 detections, where B keeps T-01. B's position uncertainty (one standard deviation) grows on every one of the 29 scans of the gap, from 4.1 m to 102 m, and is 4.0 m on the scan with a detection again. The turn moves the vehicle off B's straight-line prediction by up to 106 m, and the truth stays inside B's 95% ellipse on every scan of the gap (worst 3.0 against a limit of 5.99). The second vehicle does the same 8 s later: A switches to T-04, and B keeps T-02. `tests/test_dropout.py` checks each of these numbers.

- [Entering the tunnel, 20.00 s (frame 40), tracker B](../?recording=samples/dropout.ssr&frame=40&tracker=b) and [the same scan, tracker A](../?recording=samples/dropout.ssr&frame=40&tracker=a)
- [B coasting, 22.00 s (frame 44, uncertainty 9.5 m), tracker B](../?recording=samples/dropout.ssr&frame=44&tracker=b)
- [A's track is gone, 23.50 s (frame 47), tracker A](../?recording=samples/dropout.ssr&frame=47&tracker=a) and [the same scan, tracker B](../?recording=samples/dropout.ssr&frame=47&tracker=b)
- [Mid-turn, 28.00 s (frame 56, error 33 m), tracker B](../?recording=samples/dropout.ssr&frame=56&tracker=b)
- [End of the gap, 34.50 s (frame 69, uncertainty 102 m), tracker B](../?recording=samples/dropout.ssr&frame=69&tracker=b)
- [A's new track, 36.00 s (frame 72), tracker A](../?recording=samples/dropout.ssr&frame=72&tracker=a) and [the same scan, tracker B](../?recording=samples/dropout.ssr&frame=72&tracker=b)

## 8. Real aircraft near Heathrow

`approach.ssr` (50 polls, from `examples/approach.py`) is real data: 71 aircraft within 30 nautical miles of Heathrow, polled every 5 s from 13:11 UTC on 19 December 2026 (4.6 minutes, in a westerly wind, so arrivals line up with runways 27L and 27R). Data: adsb.lol (ODbL). The viewer shows that credit as the recording's attribution, and the trimmed polls it was built from are committed as `examples/data/approach_capture.json` with the licence note. Callsigns are as broadcast. Runways are drawn from OurAirports thresholds (public domain). There is no truth, so the numbers below are NIS, alerts and coasting only.

Both trackers read the same polls. Tracker A ("Today's tracker") is `examples/adsb_live.py` as it is, with acceleration noise 1 east and north. Tracker B ("Turn-tolerant") raises the horizontal noise to 25, enough for about 19 m/s of velocity change over a poll (a 3 degree-per-second turn at approach speed). It is not an IMM or a constant-turn filter.

Track-scans below 6000 ft turning at 1 degree per second or more (by the heading of A's velocity): there are 155 of them on 23 aircraft. A alerts on 125 of them and B on 49, and the mean NIS is 47.3 for A and 5.0 for B. Where the turn ends within 20 degrees of runway 27's heading (16 track-scans on 6 aircraft): A alerts on 10, B on 6, mean NIS 18.3 and 4.3. That is a small sample. So B changes the NIS in turns a lot and the ANIS alert count less.

B is not specific to turns. In straight flight (793 track-scans) A's mean NIS is 2.9 and B's 1.4 (about 3 would be right for a 3-D filter), A alerts on 214 and B on 43, and B's position uncertainty is 1.2 times A's. A also alerts on 27% of straight track-scans, so an alert here does not always mean a turn. The feed has 2 gaps of 20 s (every other poll is 5 s apart): on the first scan after each, A alerts on 13 and 16 tracks and B on 1 and 4. Over the recording 203 track-scans coast (an aircraft with no new position in a poll), the same ones for both trackers.

**The trade-off.** From A to B the alerts fall from 617 to 120 of 2,602 track-scans, but the tracker is less sure where each aircraft is. Its average position uncertainty (one standard deviation, level with the ground) grows from 19 m to 23 m in scans with a new position, and from 161 m to 587 m in scans without one. Nobody has labelled faults in this recording, so fewer alerts do not prove that B's setting is right. `tests/test_approach.py` checks each of these numbers.

- [First scan after a gap, 65.00 s (frame 10), tracker A](../?recording=samples/approach.ssr&frame=10&tracker=a) and [the same scan, tracker B](../?recording=samples/approach.ssr&frame=10&tracker=b)
- [WZZ919 turning onto runway 27, 140.00 s (frame 25, NIS 90), tracker A](../?recording=samples/approach.ssr&frame=25&tracker=a) and [the same scan (NIS 5.6), tracker B](../?recording=samples/approach.ssr&frame=25&tracker=b)
- [Most tracks coasting, 200.00 s (frame 34, 8 of 56), tracker A](../?recording=samples/approach.ssr&frame=34&tracker=a)

To record again, run `python examples/approach.py --capture` once (it polls adsb.lol every 5 s for about four minutes and keeps the default interval, because the API rate limits; do not loop it), check the new capture in `examples/data/`, then `python examples/approach.py --record` and `python scripts/make_gallery.py`. Rewrite the tests' numbers and the Samples text from the new capture. The numbers on this page come from the capture committed with the file, not from a live feed.

## 9. Real ships in New York harbour

`harbour.ssr` (40 scans 30 s apart, from `examples/harbour.py`) is real data: 1,529 AIS position reports from 193 ships in the Upper Bay of New York and New Jersey, from 14:15 to 14:35 UTC on Wednesday 11 September 2024. Data: NOAA and BOEM MarineCadastre AIS (public domain). The reports in the viewer's box are committed as `examples/data/harbour_ais.csv` with the source and licence note, and the shoreline drawn under them as `examples/data/harbour_coast.json`, simplified from the US Census Bureau's TIGER/Line water polygons (public domain). Names and MMSI numbers are as broadcast. There is no truth, so the numbers below are NIS, alerts and coasting only, and a ship's own broadcast speed and course describe what it was doing between two reports.

Both trackers are the same constant-velocity filter on the same reports (a ship's MMSI says which track a report belongs to, so there is no association step), and they differ only in process noise. Tracker A ("Aircraft tuning") has q = 0.01, a nearly steady path as for a cruising aircraft: it allows about 0.8 m/s of velocity change over a 60 s gap. Tracker B ("Harbour tuning") has q = 0.2, about 3.5 m/s over 60 s, a harbour speed, so a tug or ferry can stop or turn between two reports. 108 ships sent under 0.5 knot in every report and 80 passed 2 knots, 50 of them also stopped. The median gap between a ship's reports is 88 s (the longest 15 min), so 4312 of 5841 track-scans (74%) coast, the same ones for both.

Between two reports of one ship: when it changed speed or course (485 track-scans on 82 ships) A alerts on 281 and B on 47, and the mean NIS is 37.2 for A and 2.0 for B (2 degrees of freedom, so about 2 is consistent). The 59 of those where a ship stopped or got under way give A 41 alerts (mean NIS 15.4) and B 7 (0.9). Stopped ships (690 track-scans): A alerts on 59 and B on 3. 10 ships that were under way sent nothing for at least 3 min and then reported: A alerts on 2, B on 0.

B is not specific to stops and turns. On ships that kept a steady speed (151 track-scans) A's mean NIS is 9.9 and B's 0.51, and B's position uncertainty is 4.2 times A's (about 37 m against 9 m), so B would also hide a real error. The shoreline lines up with the ships: 87% of the 108 ships that never moved lie within 100 m of a drawn shoreline, and only 2 of 381 reports at 5 knots or more are within 10 m of one. `tests/test_harbour.py` checks each of these numbers.

- [URBAN JOURNEY stops, 660.00 s (frame 22, NIS 145), tracker A](../?recording=samples/harbour.ssr&frame=22&tracker=a) and [the same scan (NIS 7.5), tracker B](../?recording=samples/harbour.ssr&frame=22&tracker=b)
- [NYPD 318 after 3.5 min of silence, 330.00 s (frame 11, NIS 84), tracker A](../?recording=samples/harbour.ssr&frame=11&tracker=a) and [the same scan (NIS 9.5), tracker B](../?recording=samples/harbour.ssr&frame=11&tracker=b)
- [Most tracks coasting, 270.00 s (frame 9, 130 of 157), tracker A](../?recording=samples/harbour.ssr&frame=9&tracker=a)

To cut the extract again, download the day's file from `https://coast.noaa.gov/htdata/CMSP/AISDataHandler/2024/AIS_2024_09_11.zip` (363 MB, not committed) and run `python scripts/make_ais.py AIS_2024_09_11.zip`, adding `--shoreline` and the eight county zips named in the script to redraw the coast. Then run `python examples/harbour.py --record` and `python scripts/make_gallery.py`, and rewrite the tests' numbers and the Samples text. To use another harbour or time, change `BOX` and `START` in the script, and `ORIGIN` in `examples/harbour.py`. The numbers on this page come from the committed extract, not from the download.

## About this page

The numbers are computed from the recordings by `scripts/make_gallery.py`. CI writes the page again and fails if it differs. Add `&renderer=2d` to a link for the 2D view from above.
