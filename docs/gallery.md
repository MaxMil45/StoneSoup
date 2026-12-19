# Guided examples

Each link opens the viewer at a fixed frame of a sample recording on the chosen tracker. Add `&renderer=2d` for the Canvas view. The numbers below are computed from the recordings by `scripts/make_gallery.py`, and CI regenerates this page and fails if it differs. An alert is the ANIS flag on a track, and NEES is measured against ground truth.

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

Open a link, press the **Detections** button, and use the left and right arrow keys to step: a green diamond with a line to a track marks a detection that tracker used, and an orange X a detection it did not use (an unused detection is not necessarily clutter). **A** and **B** switch the tracker. GOSPA looks at positions against truth and the alert flag at innovation statistics, so they can disagree, and the list below picks frames where they do.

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
