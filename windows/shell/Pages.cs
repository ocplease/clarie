using System;
using System.IO;

namespace Clarie
{
    /// The HTML the shell shows itself (via NavigateToString), ported from main.swift.
    static class Pages
    {
        const string Fonts = "\"Segoe UI\",\"Microsoft YaHei UI\",sans-serif";

        /// The launch screen shown while the backend starts (and while an update installs): a still placeholder in the dashboard's
        /// layout (sidebar with the name, gray bars where the page will be), no animation, so the dashboard simply takes its place.
        /// Colors follow the dashboard (light and dark). The caption, if any, sits at the bottom.
        public static string Splash(string caption = "")
        {
            var logo = "";
            try
            {
                var png = Path.Combine(Paths.BackendDir(), "web", "logo.png");
                if (File.Exists(png)) logo = "<img src='data:image/png;base64," + Convert.ToBase64String(File.ReadAllBytes(png)) + "' alt=''>";
            }
            catch { }
            return @"<!doctype html><html><head><meta charset='utf-8'><style>
:root{--bg:#f6f6f0;--side:#efefe8;--card:#fff;--line:#ddddd5;--ph:#e6e6df;--ink:#252525;--mut:#686864}
@media(prefers-color-scheme:dark){:root{--bg:#1b1b19;--side:#151513;--card:#242422;--line:#353531;--ph:#2e2e2b;--ink:#ecece6;--mut:#a3a39b}}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);overflow:hidden;user-select:none;-webkit-user-select:none;cursor:default}
body{display:flex;font:13px " + Fonts + @";color:var(--ink)}
aside{width:232px;flex:none;background:var(--side);border-right:.5px solid var(--line);padding:18px 18px 0}
.brand{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:600;letter-spacing:.2px;height:34px;margin-bottom:14px}
.brand img{width:28px;height:28px;object-fit:contain}
main{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;padding:56px 28px 0}
.pg{width:100%;max-width:860px}
i{display:block;height:11px;border-radius:6px;background:var(--ph)}
aside i{height:12px;margin:14px 8px}
.h{height:24px;width:34%;border-radius:8px;margin:18px 0 26px}
.card{background:var(--card);border:.5px solid var(--line);border-radius:16px;padding:20px 22px 8px;margin-bottom:22px}
.card i{margin:0 0 14px}
.row{display:flex;align-items:center;gap:14px;padding:10px 0}.row b{width:36px;height:36px;border-radius:10px;background:var(--ph);flex:none}.row div{flex:1}.row div i+i{margin-top:8px;height:9px}
.cap{position:fixed;left:232px;right:0;bottom:22px;text-align:center;color:var(--mut)}
</style></head><body oncontextmenu='return false'><aside><div class='brand'>" + logo + @"<span>Clarie</span></div><i style='width:70%'></i><i style='width:55%'></i><i style='width:62%'></i></aside>
<main><div class='pg'><i class='h'></i>
<div class='card'><i style='width:22%;height:13px;margin-bottom:20px'></i><i style='width:86%'></i><i style='width:72%'></i><i style='width:80%'></i></div>
<i style='width:12%;margin:4px 0 6px'></i>
<div class='row'><b></b><div><i style='width:46%'></i><i style='width:24%'></i></div></div>
<div class='row'><b></b><div><i style='width:38%'></i><i style='width:20%'></i></div></div>
<div class='row'><b></b><div><i style='width:52%'></i><i style='width:28%'></i></div></div>
</div></main><div class='cap'>"
                + caption + "</div></body></html>";
        }

        /// A plain message in the launch screen's style, for when Clarie can't start. Details stay in the log.
        public static string Message(string text) =>
            "<!doctype html><html><head><meta charset='utf-8'><style>:root{--bg:#f6f6f0;--ink:#252525}@media(prefers-color-scheme:dark){:root{--bg:#1b1b19;--ink:#ecece6}}"
            + "html,body{margin:0;height:100%;background:var(--bg)}body{display:flex;align-items:center;justify-content:center;font:15px " + Fonts + ";color:var(--ink)}</style></head>"
            + "<body oncontextmenu='return false'>" + text + "</body></html>";

        public const string StartFailed = "Clarie 启动失败,请退出后重新打开";
    }
}
