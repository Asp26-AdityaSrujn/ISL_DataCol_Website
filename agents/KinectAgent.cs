using System;
using System.IO;
using System.Threading;
using System.Globalization;
using System.Text;
using Microsoft.Kinect;

class KinectAgent {
    static string root, control, take = "", dir = "";
    static FileStream depth, ir, mask;
    static StreamWriter times, joints;
    static int n, bodies;
    static long lastFrame, lastBeat;
    static bool recording;
    static string seen = "";
    static long begin, end;
    static byte[] temp = new byte[512 * 424 * 2];
    static ushort[] d = new ushort[512 * 424], i = new ushort[512 * 424];
    static byte[] b = new byte[512 * 424];
    static Body[] body = new Body[6];

    static long Now() {
        return (DateTime.UtcNow.Ticks - 621355968000000000L) / 10000;
    }

    static void SafeWrite(string p, Action<string> writer, bool critical = false) {
        string tmp = p + "." + Guid.NewGuid().ToString("N") + ".tmp";
        for (int k = 0; k < 5; k++) {
            try {
                writer(tmp);
                File.Copy(tmp, p, true);
                try { File.Delete(tmp); } catch { }
                return;
            } catch (Exception ex) {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                if (!(ex is IOException || ex is UnauthorizedAccessException)) throw;
                if (k == 4 && critical) throw;
                Thread.Sleep(20);
            }
        }
    }

    static void Put(string p, string text, bool critical = false) {
        SafeWrite(p, tmp => File.WriteAllText(tmp, text, new UTF8Encoding(false)), critical);
    }

    static void Bytes(string p, byte[] a) {
        SafeWrite(p, tmp => File.WriteAllBytes(tmp, a), false);
    }

    static void Start() {
        dir = Path.Combine(root, "takes", take, "kinect");
        Directory.CreateDirectory(dir);
        depth = File.Create(Path.Combine(dir, "depth.u16le"));
        ir = File.Create(Path.Combine(dir, "ir.u16le"));
        mask = File.Create(Path.Combine(dir, "body_index.u8"));
        times = new StreamWriter(Path.Combine(dir, "frames.csv"));
        joints = new StreamWriter(Path.Combine(dir, "skeleton.csv"));
        times.WriteLine("frame,host_receive_ms,depth_ticks_100ns,ir_ticks_100ns,body_index_ticks_100ns,body_ticks_100ns,tracked_bodies");
        joints.WriteLine("frame,body_id,joint,x_m,y_m,z_m,depth_x,depth_y,tracking_state,hand_left_state,hand_right_state");
        n = 0;
        bodies = 0;
        recording = true;
        Console.WriteLine("Recording " + take);
    }

    static void Finish(bool ok) {
        if (!recording) return;
        recording = false;
        depth.Dispose();
        ir.Dispose();
        mask.Dispose();
        times.Dispose();
        joints.Dispose();
        Put(
            Path.Combine(dir, "done.json"),
            "{\"ok\":" + (ok && n > 0 ? "true" : "false") +
            ",\"frames\":" + n +
            ",\"tracked_body_frames\":" + bodies +
            ",\"source\":\"Kinect SDK direct\",\"width\":512,\"height\":424,\"xef\":false}",
            true
        );
        Console.WriteLine("Saved " + n + " frames");
    }

    static void Main(string[] args) {
        if (args.Length < 1) {
            Console.Error.WriteLine("Usage: KinectAgent <data_root>");
            Environment.Exit(1);
        }
        CultureInfo.DefaultThreadCurrentCulture = CultureInfo.InvariantCulture;
        root = Path.GetFullPath(args[0]);
        control = Path.Combine(root, "control");
        Directory.CreateDirectory(control);

        var sensor = KinectSensor.GetDefault();
        if (sensor == null) throw new Exception("Kinect sensor missing");
        sensor.Open();
        Console.WriteLine("KinectAgent started. Waiting for Kinect V2 frames (data_root=" + root + ")...");
        bool announced = false;
        lastFrame = Now();

        try {
            var reader = sensor.OpenMultiSourceFrameReader(
                FrameSourceTypes.Depth | FrameSourceTypes.Infrared | FrameSourceTypes.BodyIndex | FrameSourceTypes.Body);
            try {
                while (true) {
                    long now = Now();
                    if (!recording && announced && now - lastFrame > 6000) {
                        Console.WriteLine("Kinect stream stalled (>6s) — auto-reopening sensor reader...");
                        try { reader.Dispose(); } catch { }
                        try { sensor.Close(); } catch { }
                        Thread.Sleep(500);
                        sensor.Open();
                        reader = sensor.OpenMultiSourceFrameReader(
                            FrameSourceTypes.Depth | FrameSourceTypes.Infrared | FrameSourceTypes.BodyIndex | FrameSourceTypes.Body);
                        lastFrame = Now();
                        announced = false;
                    }
                    string p = Path.Combine(control, "kinect.command");
                    if (File.Exists(p)) {
                        try {
                            string raw = File.ReadAllText(p);
                            if (raw != seen) {
                                seen = raw;
                                var a = raw.Replace("\r", "").Split('\n');
                                if (a.Length >= 3) {
                                    string act = a[0].Trim();
                                    string id = a[1].Trim();
                                    long t;
                                    long.TryParse(a[2].Trim(), out t);
                                    if (act == "start" && !recording) {
                                        take = id;
                                        begin = t;
                                        end = 0;
                                    } else if (act == "stop" && id == take) {
                                        end = t;
                                    } else if (act == "idle") {
                                        Finish(false);
                                        take = "";
                                    }
                                }
                            }
                        } catch (IOException) { }
                    }

                    if (!recording && take != "" && now >= begin && end == 0) Start();
                    if (end > 0 && now >= end) {
                        Finish(true);
                        take = "";
                        end = 0;
                    }

                    var f = reader.AcquireLatestFrame();
                    if (f != null) {
                        using (var df = f.DepthFrameReference.AcquireFrame())
                        using (var inf = f.InfraredFrameReference.AcquireFrame())
                        using (var bf = f.BodyIndexFrameReference.AcquireFrame())
                        using (var sk = f.BodyFrameReference.AcquireFrame()) {
                            if (df != null && inf != null && bf != null) {
                                if (!announced) {
                                    announced = true;
                                    Console.WriteLine("Kinect V2 streaming READY.");
                                }
                                lastFrame = Now();
                                if (recording) {
                                    df.CopyFrameDataToArray(d);
                                    inf.CopyFrameDataToArray(i);
                                    bf.CopyFrameDataToArray(b);
                                    Buffer.BlockCopy(d, 0, temp, 0, temp.Length);
                                    depth.Write(temp, 0, temp.Length);
                                    Buffer.BlockCopy(i, 0, temp, 0, temp.Length);
                                    ir.Write(temp, 0, temp.Length);
                                    mask.Write(b, 0, b.Length);

                                    int count = 0;
                                    if (sk != null) {
                                        sk.GetAndRefreshBodyData(body);
                                        foreach (var person in body) {
                                            if (!person.IsTracked) continue;
                                            count++;
                                            foreach (var j in person.Joints) {
                                                var pos = j.Value.Position;
                                                var dsp = sensor.CoordinateMapper.MapCameraPointToDepthSpace(pos);
                                                float dx = float.IsInfinity(dsp.X) || float.IsNaN(dsp.X) ? -1f : dsp.X;
                                                float dy = float.IsInfinity(dsp.Y) || float.IsNaN(dsp.Y) ? -1f : dsp.Y;
                                                joints.WriteLine("{0},{1},{2},{3},{4},{5},{6},{7},{8},{9},{10}",
                                                    n, person.TrackingId, j.Key, pos.X, pos.Y, pos.Z,
                                                    dx, dy, j.Value.TrackingState,
                                                    person.HandLeftState, person.HandRightState);
                                            }
                                        }
                                    }
                                    if (count > 0) bodies++;
                                    times.WriteLine("{0},{1},{2},{3},{4},{5},{6}",
                                        n, lastFrame, df.RelativeTime.Ticks, inf.RelativeTime.Ticks,
                                        bf.RelativeTime.Ticks, sk == null ? -1 : sk.RelativeTime.Ticks, count);
                                    n++;
                                }
                                if (now - lastBeat > 700) {
                                    df.CopyFrameDataToArray(d);
                                    inf.CopyFrameDataToArray(i);
                                    bf.CopyFrameDataToArray(b);
                                    Buffer.BlockCopy(d, 0, temp, 0, temp.Length);
                                    Bytes(Path.Combine(control, "depth.preview"), temp);
                                    Buffer.BlockCopy(i, 0, temp, 0, temp.Length);
                                    Bytes(Path.Combine(control, "ir.preview"), temp);
                                    Bytes(Path.Combine(control, "body_index.preview"), b);
                                    Put(Path.Combine(control, "kinect.heartbeat"), "ready");
                                    lastBeat = now;
                                }
                            }
                        }
                    }
                    Thread.Sleep(2);
                }
            } finally {
                try { reader.Dispose(); } catch { }
            }
        } finally {
            Finish(false);
            sensor.Close();
        }
    }
}
