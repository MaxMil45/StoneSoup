# stonesoup-webgpu-codec

Writes SS01 frames and SSR2 recordings for the Stone Soup WebGPU viewer from plain arrays and scores. It needs only numpy and scipy, not Stone Soup.

```bash
pip install "git+https://github.com/MaxMil45/StoneSoup#subdirectory=codec"
```

```python
from stonesoup_webgpu_codec import FILTER_PARTICLE, FrameEncoder, pack_recording

encoder = FrameEncoder()
packet = encoder.encode(
    {1: ([10, 1, 20, -1, 30, 0.5], covariance_6x6)},  # id: (E, vE, N, vN, U, vU), covariance
    {1: nis},  # fresh NIS per track
    seconds,
    FILTER_PARTICLE,  # generic (0) is the default
)
open("run.ssr", "wb").write(pack_recording([packet], {"scenario": "mine", "filter_labels": {"3": "Bootstrap PF"}}))
```

`pack_frame(seq, seconds, rows)` writes explicit scores with numpy only. The format is in [docs/formats.md](https://github.com/MaxMil45/StoneSoup/blob/main/docs/formats.md). The same code is also installed as `stonesoup_webgpu_codec` by the main `stonesoup-webgpu` package.
