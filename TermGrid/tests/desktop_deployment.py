"""Run after dotnet build tests/desktop. Uses hidden WebView2 with synthetic workspaces."""
import subprocess
import tempfile
from pathlib import Path

from tests._test_paths import ROOT, TEMP
from tests.browser_fixture import serve_browser_files


def run():
    smoke = ROOT / "tests/desktop/bin/Debug/net8.0-windows/Smoke.exe"
    with tempfile.TemporaryDirectory(dir=TEMP, ignore_cleanup_errors=True) as tmp:
        site = Path(tmp) / "site"
        site.mkdir()
        (site / "index.html").write_text("""<script>
        const bridge = chrome.webview;
        const ids = ['builder','slow','middle','fast'];
        const target = location.hash.split('=')[1] || 'builder';
        let start, probes = 0, summary = null;
        const events = [];
        function deploy() {
          start = performance.now();
          bridge.postMessage({action:'teamTabs', target, ids, selected:'fast',
            team:'Example', deployment:'test'});
        }
        bridge.addEventListener('message', ({data}) => {
          if (data.checkInput) {
            probes++;
            // Simulate a disconnect during the final cross-workspace check.
            if (target === 'fast' && probes === 1) localStorage.fastChecked = 'yes';
            bridge.postMessage({action:'inputStatus', target, usable:target !== 'middle' || probes !== 2});
          }
          if (data.loading) events.push('load-' + data.loading);
          if (data.result) events.push(data.result.target);
          if (data.finished) {
            summary = {ms:Math.round(performance.now()-start), events,
              passed: !data.failure && localStorage.overlap === 'yes' &&
                events.indexOf('fast') < events.indexOf('slow') &&
                events.filter(x => x === 'middle').length >= 3 &&
                events.filter(x => x === 'fast').length >= 2};
          }
        });
        setTimeout(() => {
          if (target === 'slow') localStorage.overlap = localStorage.fastChecked;
          bridge.postMessage({action:'ready', target, ids});
        },
          {builder:0, slow:1600, middle:1000, fast:500}[target]);
        </script>""", encoding="utf-8")
        with serve_browser_files(site) as url:
            result = subprocess.run([smoke, url.split(":")[-1], tmp, "--parallel"], stdout=subprocess.PIPE,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=30, stderr=subprocess.STDOUT, text=True)
            print(result.stdout)
            result.check_returncode()


if __name__ == "__main__":
    run()
