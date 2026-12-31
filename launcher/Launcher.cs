using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace ImtErpLauncher
{
    internal static class Program
    {
        private const string AppExeName = "imt_erp_settlement.exe";
        private const string PayloadResourceName = "IMT_PAYLOAD.zip";
        private const string ReadyMarkerName = ".ready";
        private const string AppTitle = "IMT 출장·외근 정산 자동화";

        [STAThread]
        private static int Main(string[] args)
        {
            string buildId = BuildInfo.BuildId;
            bool isCheckMode = HasArg(args, "--check");

            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (string.IsNullOrWhiteSpace(localAppData))
            {
                localAppData = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            }

            string runtimeBase = Path.Combine(localAppData, "IMTPlus", "erp_auto", "runtime");
            string targetDir = Path.Combine(runtimeBase, buildId);
            string readyMarker = Path.Combine(targetDir, ReadyMarkerName);
            string appExePath = Path.Combine(targetDir, AppExeName);

            try
            {
                Directory.CreateDirectory(runtimeBase);
            }
            catch (Exception ex)
            {
                ShowError("실행 준비 폴더를 만들 수 없습니다:\n" + runtimeBase + "\n\n" + ex.Message, isCheckMode);
                return 1;
            }

            // Fast path: already unpacked for this exact build
            if (!IsReady(readyMarker, appExePath))
            {
                bool extracted = EnsureExtractedWithMutex(runtimeBase, targetDir, readyMarker, appExePath, buildId, isCheckMode);
                if (!extracted)
                {
                    return 1;
                }
            }

            return LaunchApp(appExePath, targetDir, args, isCheckMode);
        }

        private static bool HasArg(string[] args, string flag)
        {
            foreach (string a in args)
            {
                if (string.Equals(a, flag, StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            return false;
        }

        private static bool IsReady(string readyMarker, string appExePath)
        {
            return File.Exists(readyMarker) && File.Exists(appExePath);
        }

        private static bool EnsureExtractedWithMutex(
            string runtimeBase,
            string targetDir,
            string readyMarker,
            string appExePath,
            string buildId,
            bool isCheckMode)
        {
            bool createdNew;
            using (var mutex = new Mutex(true, @"Local\IMT_ERP_Launcher_Extract_" + SanitizeMutexName(buildId), out createdNew))
            {
                if (!createdNew)
                {
                    // Another launcher instance is currently unpacking this build; wait for it to finish
                    try
                    {
                        mutex.WaitOne(TimeSpan.FromMinutes(2));
                    }
                    catch (AbandonedMutexException) { }
                    if (IsReady(readyMarker, appExePath))
                        return true;
                }

                try
                {
                    if (isCheckMode)
                    {
                        ExtractPayload(runtimeBase, targetDir, readyMarker, appExePath, null);
                    }
                    else
                    {
                        Application.EnableVisualStyles();
                        Application.SetCompatibleTextRenderingDefault(false);
                        Exception extractError = null;
                        using (var form = new ExtractProgressForm(buildId))
                        {
                            form.Shown += (sender, e) =>
                            {
                                ThreadPool.QueueUserWorkItem(_ =>
                                {
                                    try
                                    {
                                        ExtractPayload(runtimeBase, targetDir, readyMarker, appExePath, (pct, status) =>
                                        {
                                            form.UpdateProgress(pct, status);
                                        });
                                    }
                                    catch (Exception ex)
                                    {
                                        extractError = ex;
                                    }
                                    finally
                                    {
                                        form.CloseSafe();
                                    }
                                });
                            };
                            Application.Run(form);
                        }
                        if (extractError != null)
                            throw extractError;
                    }

                    CleanupOldRuntimes(runtimeBase, targetDir);
                    return IsReady(readyMarker, appExePath);
                }
                catch (Exception ex)
                {
                    ShowError("처음 실행 준비 중 오류가 발생했습니다:\n" + ex.Message, isCheckMode);
                    return false;
                }
            }
        }

        private static void ExtractPayload(
            string runtimeBase,
            string targetDir,
            string readyMarker,
            string appExePath,
            Action<int, string> onProgress)
        {
            string stagingDir = targetDir + ".extracting." + Process.GetCurrentProcess().Id;
            if (Directory.Exists(stagingDir))
                Directory.Delete(stagingDir, true);
            Directory.CreateDirectory(stagingDir);

            try
            {
                Assembly asm = Assembly.GetExecutingAssembly();
                using (Stream resStream = asm.GetManifestResourceStream(PayloadResourceName))
                {
                    if (resStream == null)
                        throw new InvalidOperationException("내장 실행 파일 리소스를 찾을 수 없습니다.");

                    using (var archive = new ZipArchive(resStream, ZipArchiveMode.Read))
                    {
                        int total = archive.Entries.Count;
                        int done = 0;
                        int lastPct = -1;
                        string fullStagingPrefix = Path.GetFullPath(stagingDir);
                        if (!fullStagingPrefix.EndsWith(Path.DirectorySeparatorChar.ToString()))
                            fullStagingPrefix += Path.DirectorySeparatorChar;

                        foreach (ZipArchiveEntry entry in archive.Entries)
                        {
                            string destPath = Path.GetFullPath(Path.Combine(stagingDir, entry.FullName));
                            if (!destPath.StartsWith(fullStagingPrefix, StringComparison.OrdinalIgnoreCase))
                                throw new InvalidOperationException("잘못된 압축 경로가 감지되었습니다: " + entry.FullName);

                            if (string.IsNullOrEmpty(entry.Name))
                            {
                                Directory.CreateDirectory(destPath);
                            }
                            else
                            {
                                string parent = Path.GetDirectoryName(destPath);
                                if (!string.IsNullOrEmpty(parent))
                                    Directory.CreateDirectory(parent);
                                using (Stream src = entry.Open())
                                using (FileStream dst = new FileStream(destPath, FileMode.Create, FileAccess.Write, FileShare.None, 65536))
                                {
                                    src.CopyTo(dst);
                                }
                            }

                            done++;
                            if (onProgress != null && total > 0)
                            {
                                int pct = (int)((long)done * 100 / total);
                                if (pct != lastPct)
                                {
                                    lastPct = pct;
                                    onProgress(pct, string.Format("처음 실행 준비 중... ({0}%)", pct));
                                }
                            }
                        }
                    }
                }

                string stagedExe = Path.Combine(stagingDir, AppExeName);
                if (!File.Exists(stagedExe))
                    throw new FileNotFoundException("압축 해제 후 실행 파일을 찾을 수 없습니다.", stagedExe);

                File.WriteAllText(Path.Combine(stagingDir, ReadyMarkerName), DateTime.UtcNow.ToString("o"), Encoding.UTF8);

                if (Directory.Exists(targetDir))
                {
                    try { Directory.Delete(targetDir, true); } catch { }
                }

                if (!Directory.Exists(targetDir))
                {
                    Directory.Move(stagingDir, targetDir);
                }
                else
                {
                    // Rare fallback if old targetDir still partially existed
                    File.Copy(Path.Combine(stagingDir, ReadyMarkerName), readyMarker, true);
                    try { Directory.Delete(stagingDir, true); } catch { }
                }
            }
            catch
            {
                try { if (Directory.Exists(stagingDir)) Directory.Delete(stagingDir, true); } catch { }
                throw;
            }
        }

        private static void CleanupOldRuntimes(string runtimeBase, string keepDir)
        {
            string keepFull = Path.GetFullPath(keepDir);
            try
            {
                foreach (string dir in Directory.GetDirectories(runtimeBase))
                {
                    if (string.Equals(Path.GetFullPath(dir), keepFull, StringComparison.OrdinalIgnoreCase))
                        continue;
                    try
                    {
                        Directory.Delete(dir, true);
                    }
                    catch
                    {
                        // Ignore directories currently in use by an older running instance
                    }
                }
            }
            catch { }
        }

        private static int LaunchApp(string appExePath, string workDir, string[] args, bool waitForExit)
        {
            try
            {
                string origExeDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) ?? workDir;
                var psi = new ProcessStartInfo
                {
                    FileName = appExePath,
                    Arguments = JoinArgs(args),
                    WorkingDirectory = workDir,
                    UseShellExecute = false,
                };
                psi.EnvironmentVariables["IMT_ORIG_EXE_DIR"] = origExeDir;

                Process proc = Process.Start(psi);
                if (proc == null)
                    throw new InvalidOperationException("앱 프로세스를 시작하지 못했습니다.");

                if (waitForExit)
                {
                    proc.WaitForExit();
                    return proc.ExitCode;
                }
                return 0;
            }
            catch (Exception ex)
            {
                ShowError(
                    "프로그램을 실행하지 못했습니다:\n" + ex.Message +
                    "\n\n보안 프로그램에서 아래 경로 실행을 차단했는지 확인해 주세요:\n" + appExePath,
                    waitForExit
                );
                return 1;
            }
        }

        private static string JoinArgs(string[] args)
        {
            if (args == null || args.Length == 0)
                return string.Empty;
            var sb = new StringBuilder();
            for (int i = 0; i < args.Length; i++)
            {
                if (i > 0) sb.Append(' ');
                string a = args[i] ?? string.Empty;
                if (a.Length == 0 || a.IndexOfAny(new[] { ' ', '\t', '"' }) >= 0)
                {
                    sb.Append('"').Append(a.Replace("\"", "\\\"")).Append('"');
                }
                else
                {
                    sb.Append(a);
                }
            }
            return sb.ToString();
        }

        private static string SanitizeMutexName(string s)
        {
            var sb = new StringBuilder(s.Length);
            foreach (char ch in s)
            {
                if (char.IsLetterOrDigit(ch) || ch == '_' || ch == '-' || ch == '.')
                    sb.Append(ch);
            }
            return sb.ToString();
        }

        private static void ShowError(string msg, bool silent)
        {
            if (silent)
            {
                try { Console.Error.WriteLine(msg); } catch { }
                return;
            }
            try
            {
                MessageBox.Show(msg, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            catch { }
        }
    }

    internal sealed class ExtractProgressForm : Form
    {
        private readonly Label _lblTitle;
        private readonly Label _lblStatus;
        private readonly ProgressBar _bar;

        public ExtractProgressForm(string buildId)
        {
            Text = "IMT 출장·외근 정산 자동화";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            ControlBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(380, 122);
            BackColor = Color.White;
            Font = new Font("Malgun Gothic", 9.5f, FontStyle.Regular);
            try { Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location); } catch { }

            _lblTitle = new Label
            {
                Text = "처음 실행 준비 중입니다",
                Font = new Font("Malgun Gothic", 10.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(15, 23, 42),
                Location = new Point(22, 18),
                AutoSize = true,
            };

            _lblStatus = new Label
            {
                Text = "잠시만 기다려 주세요 (최초 1회만 진행됩니다)",
                ForeColor = Color.FromArgb(71, 85, 105),
                Location = new Point(22, 46),
                Size = new Size(336, 20),
            };

            _bar = new ProgressBar
            {
                Minimum = 0,
                Maximum = 100,
                Value = 0,
                Location = new Point(22, 76),
                Size = new Size(336, 20),
            };

            Controls.Add(_lblTitle);
            Controls.Add(_lblStatus);
            Controls.Add(_bar);
        }

        public void UpdateProgress(int pct, string status)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try
            {
                BeginInvoke((Action)(() =>
                {
                    if (IsDisposed) return;
                    _bar.Value = Math.Max(0, Math.Min(100, pct));
                    _lblStatus.Text = status;
                }));
            }
            catch { }
        }

        public void CloseSafe()
        {
            if (IsDisposed || !IsHandleCreated) return;
            try
            {
                BeginInvoke((Action)(() =>
                {
                    if (!IsDisposed) Close();
                }));
            }
            catch { }
        }
    }
}
