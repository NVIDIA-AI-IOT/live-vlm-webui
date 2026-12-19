# Historical retail video measurements

These measurements came from an earlier build with recorded playback.
The current grid uses live cameras and RTSP streams. For setup, see the
[multi-camera guide](multi-camera.md). The installer no longer downloads clips.

The earlier 25 FPS tests used Pexels footage. The initial 24 FPS tests used
Intel's Video Summarization For Retail dataset, curated by Parker Lischwe
and distributed under CC BY-SA 4.0. Neither dataset is packaged here.

## Earlier segmented-preview measurements — October 5, 2026

The four-view browser test measured 21.65–21.80 completed mask frames/s per view
with descriptions disabled. With Cosmos Fast actions enabled it measured
13.53–13.57 FPS, with complete VLM response latency of 1,064 ms median and
1,367 ms p95 across 71 responses in 30 seconds. Detailed actions measured
11.67–11.70 FPS and 2,011 / 2,538 ms across 49 responses. The simultaneous
25 FPS and one-second targets were not achieved; the native clips themselves
supply only 24 fresh frames/s.

These latency figures start at server frame receipt and include preparation,
queue waiting, and the complete model answer. They exclude physical capture,
camera-to-server transfer, and browser painting. See [the Cosmos guide's
performance section](cosmos-edge-demo.md#performance-measurements-and-timing-scope)
for browser reports, the separate render-opportunity proxy, and the tested
alternatives. Recorded-video correctness and target performance are separate
results.

## Historical correctness verification — October 5, 2026

Before the 25 FPS target and batched segmentation changes, the two- and
four-stream demo passed a browser check at the former 15 FPS cap using the
actual selected MP4 clips, local YOLOE-26 Small on CUDA, and the existing Nemotron vision server.
Every stream produced mask results and its own description through WebRTC;
playback continued across multiple clip loops, and stopping removed each session.
The browser reported no JavaScript errors, and its mobile layout did not overflow.
The backend suite at that integration stage passed 157 tests after adding the
demo; this is a historical count, not the later performance-change suite.

The local evidence marker is `RETAIL_VIDEO_YOLOE_NEMOTRON_WEBRTC_PASS` in
`artifacts/retail-demo/browser-report.json`; screenshots are saved alongside it
as `ui-2-streams.png` and `ui-4-streams.png`. These are recorded-video correctness
checks on the previously verified Thor/CUDA runtime, not a sustained performance
benchmark or physical-camera validation. File decode and resizing use CPU PyAV;
YOLOE receives the resized frame on the existing serialized CUDA worker, and the
VLM receives that frame without segmentation overlays. The source keeps continuous
90 kHz timestamps across loops and at most one decoded output frame per read.
