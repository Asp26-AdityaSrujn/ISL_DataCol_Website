# ISL-Multi360 Rapid Capture — v0.2 pilot

This is source code for a real-device pilot acquisition application. It is NOT a validated production system. Windows 10/11 x64, Python 3.11, three browser-capable phones, Kinect v2 and LeapC-compatible hardware assumed. The Python backend workflow and JavaScript syntax were tested in Linux; the Windows SDK agents have NOT been compiled or run with physical sensors. No dummy sensor is included. All takes are permanently tagged `pilot_only: true` and `sync_verified: false`.

## Start here (Windows)

1. Extract to a short path (e.g. `C:\ISL-Multi360`). Install Python 3.11 x64 (with launcher), Kinect SDK 2.0, compatible Ultraleap tracking software and LeapC SDK. For Leap C++ install Visual Studio Build Tools with Desktop development with C++ / x64 MSVC. FFmpeg on PATH is optional for preview videos. Verify Kinect in Kinect Studio and Leap in Ultraleap Visualizer before starting. Close their recording/playback modes. Kinect needs its powered USB 3 adapter. Windows 11 compatibility is not guaranteed by the legacy SDK.
2. Open PowerShell in extracted folder. Run `powershell -ExecutionPolicy Bypass -File .\setup.ps1` (applies only to that process). This creates the venv and installs Python packages.
3. In the same folder run `powershell -ExecutionPolicy Bypass -File .\start.ps1`. Note the printed LAN IP and session token. Open `http://127.0.0.1:8000` on the PC and enter the token. Use a dedicated private Wi-Fi network; allow inbound TCP 8000 only on private profile, not public network. Never port-forward this server. HTTP exposes metadata/media and token to anyone able to observe the LAN; do not use HTTP for sensitive or public dataset collection.
4. For real phone acquisition use **trusted HTTPS**: install mkcert from https://github.com/FiloSottile/mkcert, run `mkcert -install`, then `mkcert -cert-file lan.pem -key-file lan-key.pem 192.168.1.100 localhost 127.0.0.1` (replace IP). Install ONLY the public rootCA.pem (from `mkcert -CAROOT`) as a trusted certificate on the three dedicated test phones; never copy the rootCA-key.pem. On iOS also enable full trust for the root under Settings > General > About > Certificate Trust Settings. Stop server, restart with `powershell -ExecutionPolicy Bypass -File .\start.ps1 -Cert lan.pem -Key lan-key.pem`. New token printed. Visit `https://<PC-IP>:8000/phone` on each phone. Certificate warnings must be resolved; don't ignore them. Remove the local CA from test phones when finished. For a non-sensitive Android-only smoke test on an isolated LAN, Chrome's `chrome://flags/#unsafely-treat-insecure-origin-as-secure` may be available: enter exact `http://<PC-IP>:8000`, enable and relaunch. This is a developer-only browser exception, not encryption; revert afterward. It is not a method for real participant collection. No guarantee the flag exists on your phone.
5. Pair left, center, right. Keep browser foregrounded, phone unlocked and battery charged. Requested 60/120 FPS is best-effort; actual browser track settings are shown. Browser recording does not provide native frame timestamps. Test for heat, dropped frames and motion blur. No audio captured.
6. In second PowerShell terminal run `powershell -ExecutionPolicy Bypass -File .\build-kinect.ps1`. It compiles the C# acquisition agent with installed .NET Framework compiler and Kinect SDK. Keep the terminal open. If SDK is installed elsewhere set `KINECTSDK20_DIR`. The agent uses direct Kinect frame capture and writes native values; it does NOT produce XEF automatically.
7. In **x64 Native Tools Command Prompt for VS** (or x64 Developer PowerShell) cd to project folder and run `powershell -ExecutionPolicy Bypass -File .\build-leap.ps1`. If SDK path differs add `-Sdk "C:\path\to\LeapSDK"`. Keep it open. Requires `include\LeapC.h` and `lib\x64\LeapC.lib` and compatible DLL/service. Set tracking mode Desktop in Ultraleap software for upward sensor. Check that hands are seen by the Visualizer.
8. All three phones and two sensors should show READY. Check every preview manually (the images update about 1–2 times/s, not full video). Enter pseudonymous participant ID, gloss/sentence, repetition, condition, posture, calibration ID, optional height/lux and notes. Mark consent and placement only if actually completed. All five roles selected by default; deselect only for device-specific diagnostics. A subset take can never be considered complete five-device acquisition.
9. Start. Wait for countdown to end; signer performs natural sign with lead-in/tail. Stop, wait until finalization completes, inspect take review. Previews generated asynchronously within server process; reopen Review after processing. Approve pilot, reject or retake. Retake pre-fills metadata and creates new ID; never overwrite raw takes. Phone recovery link saves the last local video manually if an upload fails; retry button retries while page remains open. Browser memory is not crash-proof; do not close or reload while recording or uploading.
10. Repeat a 10-second pilot, then 20 different signs before recruiting/collecting at scale. Copy dataset to a separate encrypted backup. Stop with Ctrl+C only when idle. Keep data private.

## Custom dataset drive

Use identical absolute path for each process, e.g. add `-DataRoot D:\ISL_Data` to start.ps1, build-kinect.ps1, build-leap.ps1. Never point two server instances at same data root. Keep >2 GiB free minimum (real sessions need much more). Each take has its own UUID. For actual collection use SSD active storage and regular backups.

## XEF fallback and limitations

The rapid Kinect agent deliberately bypasses XEF extraction by recording the sensor's unmodified numeric depth, infrared and body-index frames together with native timestamps, skeleton CSV and preview images. This is not a substitute for an original XEF if your protocol mandates it. Use Kinect Studio Record tab, select depth/IR/body index/body streams, record a separate matching trial or simultaneous capture if the Studio service and SDK coexist on your machine, stop and save XEF. Do not confuse separate trials with the same take. Attach only a genuinely corresponding file using:

```
.\.venv\Scripts\python.exe attach_xef.py "data\takes\<id>" "C:\path\original.xef"
```

Attachment explicitly records unverified synchronization. For offline extraction of legacy XEF, Microsoft Kinect Studio playback can feed a Kinect SDK reader, but this package does not implement automated XEF playback/extraction or validate which XEF streams are present. Do not use the live agent while playing unrelated XEF files. If original XEF is mandatory, block official collection until automated XEF support is implemented and tested. Manual recording is not guaranteed synchronized and can interfere with sensor availability.

## Raw data format

```
data/
  index.sqlite3
  control/                         # temporary device IPC / live previews
  takes/<uuid>/manifest.json       # metadata, audit and review history
  takes/<uuid>/left/video.webm    # or video.mp4
  takes/<uuid>/left/timing.json   # clock offset and preview timing (not encoded frame timestamps)
  takes/<uuid>/center/...
  takes/<uuid>/right/...
  takes/<uuid>/kinect/depth.u16le # N x 424 x 512 little endian uint16, mm
  takes/<uuid>/kinect/ir.u16le    # N x 424 x 512 little endian uint16
  takes/<uuid>/kinect/body_index.u8 # N x 424 x 512 uint8 labels 0..5, 255 background
  takes/<uuid>/kinect/frames.csv   # native relative times, host receipt, tracked body count
  takes/<uuid>/kinect/skeleton.csv # joint coordinates in metres; tracking state
  takes/<uuid>/leap/frames.csv    # frame ID, device microseconds, receipt, hand count
  takes/<uuid>/leap/hands.csv     # native bone endpoints and palm/wrist in mm
  takes/<uuid>/*/done.json        # status markers; not proof of scientific quality
  takes/<uuid>/processing_report.json
```

Read a raw stream with `np.fromfile(path,dtype='<u2').reshape(-1,424,512)` (body-index uses `u1`). Use native timestamps, not nominal frame counts, for alignment. Kinect uses multisource frames and only saves sets with all three image streams available. Missing body/hand frames are explicitly counted; a tracked skeleton is not ground truth. Leap IDs may change when tracking is lost. The live Leap preview is an XY projection, not a rotatable 3D viewer. FFmpeg review videos are rendered at nominal 30 FPS and are not temporally aligned; raw values are preserved. The server's approval gate checks that reported files exist and that agents reported completion; this is not full content verification or linguistic validation. Use FFprobe for measured RGB FPS/frame counts and visual playback. The API test uses dummy bytes only and does not verify video codecs.

Manual preview processing: `.\.venv\Scripts\python.exe process_take.py data\takes\<id>`.

## Adverse-condition collection protocol

Use `conditions.csv`. Baseline and adverse conditions must be matched on signer, gloss, repetition, camera calibration and ideally session; change one factor at a time. Separate seated/standing in posture metadata. For standing, adjust all camera frames and Leap position to accommodate natural signing; record a new calibration ID if hardware moves. Do not modify natural signs to keep hands visible to Leap. Measure lux at the signer where possible. Record missing sensor data rather than fabricate. Do not use severe darkness, deliberately hazardous or uncomfortable conditions. Participants can stop at any point.

Pilot: 5 fluent signers x 20 glosses x 2 reps = 200 baseline performances. Add 10 glosses x 5 signers x 2 reps x 4 challenge conditions = 400 extra performances. Continuous: collect several natural prompts per signer, with fluent reviewer annotations; separate training from held-out signers and prompts. Obtain institutional ethics approval and accessible consent before collecting identifiable data, including specific data-sharing permission. Do not collect names or unnecessary personal information in this app.

## Acceptance gate before official dataset collection

- All five agents return real data and each preview shows the expected modality; verify file durations and native frame counts. Check hands, face, signing volume, clipping and motion blur.
- Calibrate intrinsics/extrinsics with shared calibration board; measure camera viewing angles and reprojection error. The system does NOT automatically validate 270-degree coverage.
- Record a visible timing event and shared body/hand motion; measure inter-device residual error and clock drift. Current scheduling is best-effort host epoch + phone offset; it is not hardware synchronization or measured per-frame time mapping.
- Test active IR interference by capturing each device separately and together. Check hand tracking at face/chest/waist and in seated and standing setups.
- Verify 60/120 FPS from actual encoded output. Browser client may encode lower FPS. Native Camera2/AVFoundation client needed for guaranteed supported high-speed mode and sensor timestamps.
- Check Kinect raw byte length = frames*512*424*2 (depth/IR), or *1 (mask); check CSV frame counts, Leap hand coverage, and file checksums. Human reviewer confirms linguistic correctness. Set calibrated thresholds after pilot.
- Official dataset features not included: native APK, XEF automation, full pose extraction/triangulation, automatic placement/QC, synchronized frame-by-frame review, full participant/gloss registries, production authentication/RBAC and consent storage, dataset release tooling. Every take remains pilot-only; promotion is a separate future validation step.

## Testing

Run `.\.venv\Scripts\python.exe -m pip install httpx` then `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`. Tests use temporary data and simulated API heartbeat/upload bytes, not real capture. Source code has no hardware executables or SDK redistributed. All native hardware builds and timings are unverified until tested on Windows.
