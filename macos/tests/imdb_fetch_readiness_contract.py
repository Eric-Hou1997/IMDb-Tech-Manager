#!/usr/bin/env python3
"""Incomplete DOMs are not ready; valid IMDb payloads may load WAF scripts."""
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("imdb_readiness_engine", ROOT / "engine/mac-engine.py")
eng = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eng)


def page(empty=False):
    title = {"runtimes": {"edges": []}, "technicalSpecifications": {}}
    if not empty:
        title["technicalSpecifications"]["cameras"] = {
            "items": [{"camera": "Sony CineAlta Venice", "attributes": []}]
        }
    data = {"props": {"pageProps": {"aboveTheFoldData": title}}}
    return '<html><script>var awsWafCookieDomainList=[];</script><script type="application/json" id="__NEXT_DATA__">%s</script></html>' % json.dumps(data)


partial = '<html><head><title>IMDb technical specifications</title>' + ' ' * 21000 + '</head><body></body></html>'
challenge = '<html><script>var awsWafCookieDomainList=[];</script><div id="challenge-container">Verify that you\'re not a robot</div></html>'
malformed = '<html><script>var AwsWafIntegration={};</script><script id="__NEXT_DATA__">not JSON</script></html>'
wrong_schema = '<html><script>var AwsWafIntegration={};</script><script id="__NEXT_DATA__">{"runtimes":[],"technicalSpecifications":[]}</script></html>'
unrelated = '<script>var AwsWafIntegration={};</script><script id="__NEXT_DATA__">{"props":{"technicalSpecifications":"still loading"}}</script>'
valid = page()
empty = page(empty=True)

assert not eng._looks_like_full_imdb_dom(partial), "A 20 KB metadata-only document is not a completed technical page"
for body in (valid, empty):
    assert eng._looks_like_full_imdb_dom(body)
    assert not eng.is_waf_challenge(body), "A valid technical payload must survive WAF integration scripts"
for body in (challenge, malformed, wrong_schema, unrelated):
    assert eng.is_waf_challenge(body)
    assert not eng._looks_like_full_imdb_dom(body)
assert eng._response_is_waf_challenge(202, {"x-amzn-waf-action": "challenge"}, valid)

with tempfile.TemporaryDirectory(prefix="itm-readiness-") as raw:
    folder = pathlib.Path(raw)
    eng.APP, eng.CACHE = folder, folder / "cache"
    eng.CACHE.mkdir()
    eng.fetch_direct = lambda url: ("", "direct-waf-202")
    eng.fetch_webkit = lambda url: (valid, "webkit-dom")
    eng.chrome = lambda: None
    result = eng._get_specs_network("tt3291150", force=True)
    assert result["ok"] and result["specs"]["Camera"] == ["Sony CineAlta Venice"], result
    assert result["renderer"] == "system-webkit"
    assert eng._specs_from_raw_cache("tt3291150")["ok"], "The same valid page must remain reusable from raw cache"
    eng.fetch_webkit = lambda url: (empty, "webkit-dom")
    result = eng._get_specs_network("tt0000001", force=True)
    assert result["status"] == "no-tech" and not result["ok"], result
    eng.fetch_webkit = lambda url: (challenge, "webkit-waf")
    result = eng._get_specs_network("tt0000002", force=True)
    assert result["status"] == "imdb-waf-challenge" and not result["ok"], result
    assert not eng._raw_cache_files("tt0000002")[1].exists()

    if sys.platform == "darwin":
        # Exercise the compiled Objective-C classifiers, rather than checking
        # source strings. This creates no window and makes no network request.
        harness = folder / "native-readiness.m"
        harness.write_text('''#define main imdb_fetcher_main
#include "%s"
#undef main
int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSString *html = [NSString stringWithContentsOfFile:[NSString stringWithUTF8String:argv[1]] encoding:NSUTF8StringEncoding error:NULL];
        IMDBWebKitFetchDelegate *delegate = [IMDBWebKitFetchDelegate new];
        printf("%%d %%d\\n", [delegate isFullIMDbDOM:html], [delegate isChallenge:html]);
    }
    return 0;
}
''' % (ROOT / "native/IMDbWebKitFetcher.m"))
        binary = folder / "native-readiness"
        subprocess.run(["xcrun", "clang", "-fobjc-arc", "-framework", "Cocoa", "-framework", "WebKit", str(harness), "-o", str(binary)], check=True, timeout=45)
        for name, body, expected in [("partial", partial, "0 0"), ("valid", valid, "1 0"), ("empty", empty, "1 0"), ("challenge", challenge, "0 1"), ("malformed", malformed, "0 1"), ("wrong-schema", wrong_schema, "0 1"), ("unrelated", unrelated, "0 1")]:
            fixture = folder / (name + ".html")
            fixture.write_text(body)
            result = subprocess.run([str(binary), str(fixture)], check=True, text=True, capture_output=True, timeout=10)
            assert result.stdout.strip() == expected, (name, result.stdout)

print("OK IMDb readiness: partial DOM rejected, valid WAF-integrated payload accepted, challenge/invalid/empty/cache behavior preserved")
