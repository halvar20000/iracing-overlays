using System;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using Newtonsoft.Json.Linq;

namespace CASCommunity.Core
{
    /// <summary>version.json next to the driver zip on the GitHub release "simhub-plugin"
    /// (written by make_driver_package.py --upload).</summary>
    public class UpdateInfo
    {
        public const string Base = "https://github.com/halvar20000/iracing-overlays/releases/download/simhub-plugin/";
        public const string InfoUrl = Base + "version.json", ZipUrl = Base + "CAS-SimHub-Plugin.zip";

        public string Version = "", Sha256 = "", De = "", En = "";

        /// <summary>null = not usable.</summary>
        public static UpdateInfo Parse(string json)
        {
            try
            {
                var o = JObject.Parse(json);
                var i = new UpdateInfo { Version = ((string)o["version"] ?? "").Trim(), Sha256 = ((string)o["sha256"] ?? "").Trim().ToLowerInvariant(), De = (string)o["de"] ?? "", En = (string)o["en"] ?? "" };
                return System.Version.TryParse(i.Version, out _) && i.Sha256.Length == 64 ? i : null;
            }
            catch { return null; }
        }

        /// <summary>0.10.0 is newer than 0.9.1.</summary>
        public bool NewerThan(string mine) =>
            System.Version.TryParse(Version, out var a) && System.Version.TryParse(mine, out var b) && a > b;

        public bool Matches(byte[] zip)
        {
            using (var h = SHA256.Create())
                return BitConverter.ToString(h.ComputeHash(zip)).Replace("-", "").ToLowerInvariant() == Sha256;
        }

        /// <summary>Unpacks the package into dir and returns the path of Install-CAS.ps1.</summary>
        public static string Unpack(byte[] zip, string dir)
        {
            string root = Path.GetFullPath(dir) + Path.DirectorySeparatorChar, script = null;
            using (var z = new ZipArchive(new MemoryStream(zip), ZipArchiveMode.Read))
                foreach (var e in z.Entries)
                {
                    if (e.Name == "") continue;
                    string path = Path.GetFullPath(Path.Combine(root, e.FullName));
                    if (!path.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("bad path in the zip");
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    using (var from = e.Open()) using (var to = File.Create(path)) from.CopyTo(to);
                    if (e.Name == "Install-CAS.ps1") script = path;
                }
            return script ?? throw new InvalidDataException("no installer in the zip");
        }
    }
}
