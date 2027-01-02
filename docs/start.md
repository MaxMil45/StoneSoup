# Stone Soup viewer guides

[Python API reference](api.html)

[Open the viewer](../) or download [radar](../samples/radar.ssr), [comparison](../samples/compare.ssr) and [turn](../samples/turn.ssr) recordings. For a step-by-step walkthrough on real ships and aircraft using `score()`, `try_fix()`, `show(tracks)` and `show(fix)`, open [examples/notebook.ipynb](https://github.com/MaxMil45/StoneSoup/blob/main/examples/notebook.ipynb) (backed by [examples/semi_real.py](https://github.com/MaxMil45/StoneSoup/blob/main/examples/semi_real.py)). For Python examples install the wheel, then download the linked scripts into one directory.

## What you are looking at

The viewer opens with a short introduction: one target, a tracker that is wrong and sure of itself, and a second one that copes. **Intro** plays it again. Each volume is where a tracker says its target is, at the size and shape the tracker reports. Orange means the measurements keep landing outside it. The panel starts with a verdict on the selected track, and **NIS**, **ANIS**, **NEES** and the other terms open a definition when clicked.

## First tracker

Run [stonesoup_tracker.py](stonesoup_tracker.py) with Python. Open the printed URL and select a track. The dashed line projects velocity for three seconds. Turn on truth to compare the estimate with the simulated position. Stop with Ctrl+C.

## Compare two trackers

Keep the first script beside [compare_trackers.py](compare_trackers.py). Run the latter and switch between Nominal and High Q. Both see the same detections. Compare the track counts before interpreting scores because the second tracker requires more hits to start a track.

## ADS-B

Run [adsb_live.py](adsb_live.py) with `--airport LHR` for a network-backed feed. Keep the default polling interval. The marker is the query centre. Select a callsign and watch the track coast between fixes. No truth is supplied, so NEES is unavailable.

## Read the consistency plots

Open the radar recording and scrub to 19.15 seconds. Select T-01. NIS measures the surprise of one measurement relative to its predicted uncertainty. ANIS averages recent innovations. An amber "ANIS over limit" means the average exceeds the displayed upper bound. Teal indicates no current alert. A grey coasting track has no new measurement. Switch to NEES to compare state error with covariance using matched truth. Sustained high values can mean underestimated uncertainty or a missed manoeuvre. One exceedance alone is not a diagnosis.

## Troubleshooting

Without WebGPU use the automatic top-down view or append `?renderer=2d`. For a busy port use `monitor(tracker, port=0)` and follow its printed URL. In Colab the browser cannot reach the kernel's loopback server. Download a recording and open it locally or try the optional notebook extra.

## A seeded filter without a viewer dependency

Download [seeded.py](seeded.py). With just Stone Soup and NumPy installed run `python seeded.py`. The filter predicts a 3D constant-velocity target at 20 Hz. Before each update it solves the innovation covariance system and scores the residual. For seed 42 the 100 updates give mean NIS 2.562613 on Stone Soup 1.9 and 1.9.1. Compare this with the three measured coordinates, allowing for sampling variation.

Install the viewer wheel to run `python seeded.py --record session.ssr`. Open the resulting file from the viewer. Add `--live` to replay the same sequence over loopback and stop with Ctrl+C.
