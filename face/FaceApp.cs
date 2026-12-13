using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Windows.Forms;

namespace AureliaFace
{
    static class Program
    {
        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new FaceForm());
        }
    }

    class FaceForm : Form
    {
        const int W = 800, H = 800;
        const double FaceScale = 0.90;
        const double MsPerChar = 95.0;
        static readonly string BaseDir = Path.GetDirectoryName(Application.ExecutablePath);
        static readonly string ImgPath = Path.Combine(BaseDir, "face-800.png");
        static readonly string CmdPath = Path.Combine(BaseDir, "face_cmd.txt");
        static readonly string SayPath = Path.Combine(BaseDir, "face_say.txt");

        const double CLOSE_MS = 55.0;
        const double HOLD_MS = 45.0;
        const double OPEN_MS = 100.0;
        const double TOTAL_MS = CLOSE_MS + HOLD_MS + OPEN_MS;

        readonly Bitmap face;
        readonly SolidBrush bgBrush;
        readonly Color bg = Color.FromArgb(4, 4, 4);
        readonly Rectangle[] eyes;
        readonly Rectangle[] brows;
        readonly Timer animTimer = new Timer();
        readonly Timer screenTimer = new Timer();
        readonly Random rnd = new Random();
        readonly Font captionFont;
        readonly SolidBrush captionBrush;
        readonly StringFormat captionFormat;

        int nextBlinkIn = 1400;
        int blinkElapsed = -1;
        bool chained = false;
        double blinkAmount = 0.0;

        double curEye = 1.0, curBrowL = 0.0, curBrowR = 0.0, curHeadY = 0.0, curBrowFlat = 0.0;
        double tgtEye = 1.0, tgtBrowL = 0.0, tgtBrowR = 0.0, tgtHeadY = 0.0, tgtBrowFlat = 0.0;

        string curStateName = "idle";
        DateTime stateSince = DateTime.Now;
        bool autoReturn = true;
        DateTime lastCmdWrite = DateTime.MinValue;
        int cmdCounter = 0;

        string sayText = "";
        int sayShown = 0;
        bool speaking = false;
        DateTime sayStart = DateTime.Now;
        DateTime sayDoneAt = DateTime.MinValue;
        DateTime lastSayWrite = DateTime.MinValue;
        int sayCounter = 0;
        string[] sayLines = new string[0];
        int sayLineIdx = 0;
        bool loopMode = false;
        double capAlpha = 1.0;
        DateTime resumeAt = DateTime.MinValue;

        double lastPaintedEye = -99, lastPaintedBL = -99, lastPaintedBR = -99, lastPaintedHY = -99, lastPaintedBlink = -99, lastPaintedFlat = -99;
        double lastPaintedAlpha = -99;
        int lastPaintedShown = -1;

        public FaceForm()
        {
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            BackColor = bg;
            TopMost = true;
            ShowInTaskbar = false;
            Text = "Aurelia Face";
            DoubleBuffered = true;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer, true);
            Bounds = new Rectangle(-4000, -4000, W, H);

            face = new Bitmap(ImgPath);
            bgBrush = new SolidBrush(bg);
            eyes = new Rectangle[] {
                new Rectangle(60, 258, 262, 250),
                new Rectangle(458, 232, 324, 256)
            };
            brows = new Rectangle[] {
                new Rectangle(94, 118, 212, 80),
                new Rectangle(452, 118, 258, 100)
            };

            captionFont = new Font("Microsoft YaHei", 40, FontStyle.Regular, GraphicsUnit.Pixel);
            captionBrush = new SolidBrush(Color.FromArgb(245, 245, 245));
            captionFormat = new StringFormat();
            captionFormat.Alignment = StringAlignment.Center;
            captionFormat.LineAlignment = StringAlignment.Center;

            animTimer.Interval = 16;
            animTimer.Tick += AnimTick;
            screenTimer.Interval = 1500;
            screenTimer.Tick += ScreenTick;
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            PlaceOnFaceScreen();
            ApplyState("idle");
            animTimer.Start();
            screenTimer.Start();
        }

        void PlaceOnFaceScreen()
        {
            Screen target = FindFaceScreen();
            if (target == null) { if (Visible) Hide(); return; }
            Rectangle b = target.Bounds;
            if (Left != b.X || Top != b.Y || Width != b.Width || Height != b.Height)
                Bounds = b;
            if (!Visible) Show();
        }

        static Screen FindFaceScreen()
        {
            Screen fallback = null;
            foreach (Screen s in Screen.AllScreens)
            {
                if (s.Primary) continue;
                if (s.Bounds.Width == s.Bounds.Height) return s;
                if (fallback == null) fallback = s;
            }
            return fallback;
        }

        void ScreenTick(object sender, EventArgs e) { PlaceOnFaceScreen(); }

        void ApplyState(string name)
        {
            double e = 1.0, bl = 0.0, br = 0.0, hy = 0.0, flat = 0.0;
            bool auto = true;
            switch (name)
            {
                case "calm":     e = 1.00; bl =   0; br =   0; flat = 0.45; hy =  0; break;
                case "greet":    e = 1.00; bl = -11; br = -11; hy = -5; break;
                case "thinking": e = 1.00; bl =   9; br =  -7; hy =  0; auto = false; break;
                case "placed":   e = 1.00; bl =  -9; br =  -9; hy = -2; break;
                case "win":      e = 1.00; bl = -11; br = -11; hy = -3; break;
                case "lose":     e = 1.00; bl =  15; br =  15; hy =  5; break;
                case "draw":     e = 1.00; bl =   2; br =   2; hy =  0; break;
                default:         name = "idle"; e = 1.00; bl = 0; br = 0; hy = 0; break;
            }
            tgtEye = e; tgtBrowL = bl; tgtBrowR = br; tgtHeadY = hy; tgtBrowFlat = flat;
            curStateName = name;
            autoReturn = auto;
            stateSince = DateTime.Now;
        }

        void CheckCmd()
        {
            try
            {
                if (!File.Exists(CmdPath)) return;
                DateTime wt = File.GetLastWriteTimeUtc(CmdPath);
                if (wt == lastCmdWrite) return;
                lastCmdWrite = wt;
                string txt = File.ReadAllText(CmdPath).Trim().ToLowerInvariant();
                if (txt.Length == 0) return;
                ApplyState(txt);
            }
            catch { }
        }

        void CheckSay()
        {
            try
            {
                if (!File.Exists(SayPath)) return;
                DateTime wt = File.GetLastWriteTimeUtc(SayPath);
                if (wt == lastSayWrite) return;
                lastSayWrite = wt;
                string txt = File.ReadAllText(SayPath).Trim().TrimStart('\uFEFF');
                if (txt.Length == 0) return;

                if (txt.Trim().ToLowerInvariant() == "@stop")
                {
                    speaking = false;
                    sayText = "";
                    sayShown = 0;
                    capAlpha = 1.0;
                    sayLines = new string[0];
                    loopMode = false;
                    return;
                }

                txt = txt.Replace("\r", "").Replace("\n", " ");
                if (txt.StartsWith("@loop"))
                {
                    loopMode = true;
                    txt = txt.Substring(5).Trim();
                    string[] raw = txt.Split('|');
                    var list = new System.Collections.Generic.List<string>();
                    foreach (string s in raw)
                    {
                        string t = s.Trim();
                        if (t.Length == 0) continue;
                        if (t.Length > 36) t = t.Substring(0, 36);
                        list.Add(t);
                    }
                    if (list.Count == 0) return;
                    sayLines = list.ToArray();
                }
                else
                {
                    loopMode = false;
                    if (txt.Length > 36) txt = txt.Substring(0, 36);
                    sayLines = new string[] { txt };
                }
                sayLineIdx = 0;
                StartLine();
            }
            catch { }
        }

        void StartLine()
        {
            if (sayLines.Length == 0) return;
            if (sayLineIdx >= sayLines.Length) sayLineIdx = 0;
            sayText = sayLines[sayLineIdx];
            sayShown = 0;
            capAlpha = 1.0;
            sayStart = DateTime.Now;
            sayDoneAt = DateTime.MinValue;
            speaking = true;
        }

        void AnimTick(object sender, EventArgs e)
        {
            if (blinkElapsed < 0)
            {
                nextBlinkIn -= animTimer.Interval;
                if (nextBlinkIn <= 0) blinkElapsed = 0;
            }
            else
            {
                blinkElapsed += animTimer.Interval;
                double t = blinkElapsed;
                double amt;
                if (t < CLOSE_MS) amt = t / CLOSE_MS;
                else if (t < CLOSE_MS + HOLD_MS) amt = 1.0;
                else if (t < TOTAL_MS) amt = 1.0 - (t - CLOSE_MS - HOLD_MS) / OPEN_MS;
                else
                {
                    amt = 0.0;
                    blinkElapsed = -1;
                    if (!chained && rnd.NextDouble() < 0.22) { chained = true; nextBlinkIn = rnd.Next(170, 290); }
                    else { chained = false; nextBlinkIn = rnd.Next(1500, 4500); }
                }
                blinkAmount = amt;
            }

            double k = 0.18;
            curEye += (tgtEye - curEye) * k;
            curBrowL += (tgtBrowL - curBrowL) * k;
            curBrowR += (tgtBrowR - curBrowR) * k;
            curHeadY += (tgtHeadY - curHeadY) * k;
            curBrowFlat += (tgtBrowFlat - curBrowFlat) * k;

            if (autoReturn && curStateName != "idle" && (DateTime.Now - stateSince).TotalSeconds > 2.6)
                ApplyState("idle");

            if (++cmdCounter >= 12) { cmdCounter = 0; CheckCmd(); }
            if (++sayCounter >= 6) { sayCounter = 0; CheckSay(); }

            if (!speaking && loopMode && resumeAt != DateTime.MinValue && DateTime.Now >= resumeAt)
            {
                resumeAt = DateTime.MinValue;
                sayLineIdx = 0;
                StartLine();
            }

            if (speaking && sayText.Length > 0)
            {
                int shown = (int)((DateTime.Now - sayStart).TotalMilliseconds / MsPerChar);
                if (shown > sayText.Length) shown = sayText.Length;
                if (shown != sayShown) sayShown = shown;

                if (shown >= sayText.Length)
                {
                    if (sayDoneAt == DateTime.MinValue) sayDoneAt = DateTime.Now;
                    else
                    {
                        double elapsed = (DateTime.Now - sayDoneAt).TotalSeconds;
                        if (loopMode)
                        {
                            bool isLast = (sayLineIdx >= sayLines.Length - 1);
                            if (isLast)
                            {
                                if (elapsed > 1.2)
                                {
                                    capAlpha -= 0.012;
                                    if (capAlpha <= 0)
                                    {
                                        capAlpha = 0;
                                        speaking = false;
                                        sayShown = 0;
                                        sayText = "";
                                        resumeAt = DateTime.Now.AddSeconds(1.5);
                                    }
                                }
                            }
                            else if (elapsed > 1.8)
                            {
                                sayLineIdx++;
                                StartLine();
                            }
                        }
                        else
                        {
                            if (elapsed > 1.2)
                            {
                                capAlpha -= 0.012;
                                if (capAlpha <= 0)
                                {
                                    capAlpha = 0;
                                    speaking = false;
                                    sayDoneAt = DateTime.MinValue;
                                    sayShown = 0;
                                    sayText = "";
                                    sayLines = new string[0];
                                }
                            }
                        }
                    }
                }
            }

            bool changed =
                Math.Abs(curEye - lastPaintedEye) > 0.002 ||
                Math.Abs(curBrowL - lastPaintedBL) > 0.05 ||
                Math.Abs(curBrowR - lastPaintedBR) > 0.05 ||
                Math.Abs(curHeadY - lastPaintedHY) > 0.05 ||
                Math.Abs(curBrowFlat - lastPaintedFlat) > 0.002 ||
                Math.Abs(blinkAmount - lastPaintedBlink) > 0.002 ||
                Math.Abs(capAlpha - lastPaintedAlpha) > 0.01 ||
                sayShown != lastPaintedShown;
            if (changed)
            {
                lastPaintedEye = curEye; lastPaintedBL = curBrowL; lastPaintedBR = curBrowR;
                lastPaintedHY = curHeadY; lastPaintedBlink = blinkAmount; lastPaintedFlat = curBrowFlat;
                lastPaintedAlpha = capAlpha; lastPaintedShown = sayShown;
                Invalidate();
            }
        }

        void DrawBrow(Graphics g, Rectangle r, double offset, double amt, double flat)
        {
            int dy = (int)Math.Round(offset);
            double squash = 1.0 - amt * 0.14 - flat * 0.45;
            if (squash < 0.28) squash = 0.28;
            int h = (int)Math.Round(r.Height * squash);
            if (h < 8) h = 8;
            int newTop = r.Bottom - h + dy;
            int top = Math.Min(r.Top, newTop);
            int bottom = Math.Max(r.Bottom, newTop + h);
            g.FillRectangle(bgBrush, new Rectangle(r.X, top, r.Width, bottom - top));
            g.DrawImage(face, new Rectangle(r.X, newTop, r.Width, h), r, GraphicsUnit.Pixel);
        }

        void DrawEye(Graphics g, Rectangle r, double factor)
        {
            int h = (int)Math.Round(r.Height * factor);
            if (h < 5) h = 5;
            g.FillRectangle(bgBrush, r);
            g.DrawImage(face, new Rectangle(r.X, r.Bottom - h, r.Width, h), r, GraphicsUnit.Pixel);
        }

        void DrawCaption(Graphics g)
        {
            if (sayShown <= 0 || sayText.Length == 0) return;
            int n = Math.Min(sayShown, sayText.Length);
            string vis = sayText.Substring(0, n);
            int a = (int)(255 * capAlpha);
            if (a < 0) a = 0; if (a > 255) a = 255;
            captionBrush.Color = Color.FromArgb(a, 245, 245, 245);
            RectangleF rect = new RectangleF(20, 676, 760, 118);
            GraphicsState st = g.Save();
            g.TranslateTransform(28f, 0f);
            g.DrawString(vis, captionFont, captionBrush, rect, captionFormat);
            g.Restore(st);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.Clear(bg);
            g.InterpolationMode = InterpolationMode.HighQualityBilinear;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAlias;

            GraphicsState saved = g.Save();
            float off = (float)((800 - 800 * FaceScale) / 2.0);
            g.TranslateTransform(off, off);
            g.ScaleTransform((float)FaceScale, (float)FaceScale);

            g.DrawImage(face, 0, 0, W, H);

            for (int i = 0; i < brows.Length; i++)
            {
                double boff = (i == 0 ? curBrowL : curBrowR) + blinkAmount * 12.0;
                if (Math.Abs(boff) < 0.3 && blinkAmount < 0.01 && curBrowFlat < 0.005) continue;
                DrawBrow(g, brows[i], boff, blinkAmount, curBrowFlat);
            }

            double eyeFactor = curEye * (1.0 - blinkAmount);
            if (eyeFactor < 0.999)
            {
                foreach (Rectangle r in eyes) DrawEye(g, r, eyeFactor);
            }

            g.Restore(saved);

            if (sayShown > 0) DrawCaption(g);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                animTimer.Dispose(); screenTimer.Dispose();
                face.Dispose(); bgBrush.Dispose();
                captionFont.Dispose(); captionBrush.Dispose(); captionFormat.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}