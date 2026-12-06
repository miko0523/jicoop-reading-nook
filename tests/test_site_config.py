# 站点外观配置：站名（site_name）与顶栏可选返回链接（home_link）。
# 覆盖：解析与报错（URL 只许 http/https 或单斜杠开头的本站路径）、启动闸门、
# 真服务里站名进页面标题/顶栏/登录页、/api/members 下发 site 段、不配 home_link 时不下发。
import importlib.util
import os
import unittest

from live_app import LiveApp, import_only

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
_spec = importlib.util.spec_from_file_location("site_config_under_test", os.path.join(APP_DIR, "site_config.py"))
site_config = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site_config)

PASS = "site-config-test-passcode"


class ParseTests(unittest.TestCase):
    def test_defaults(self):
        site = site_config.parse({})
        self.assertEqual(site.public_dict(), {"name": site_config.DEFAULT_SITE_NAME, "home_link": None,
                                              "flip_sound_url": None})

    def test_name_and_link(self):
        site = site_config.parse({"site_name": " 小书房 ", "home_link": {"label": "回首页", "url": "/portal/"}})
        self.assertEqual(site.public_dict(), {"name": "小书房", "home_link": {"label": "回首页", "url": "/portal/"},
                                              "flip_sound_url": None})
        site = site_config.parse({"home_link": {"label": "Home", "url": "https://example.com/a?b=1#c"}})
        self.assertEqual(site.home_link["url"], "https://example.com/a?b=1#c")

    def test_unsafe_urls_rejected(self):
        for url in ("javascript:alert(1)", "//evil.example.com/", "data:text/html,x", "http:/nohost",
                    "https://example.com/a b", "/a\\b", "ftp://example.com/", "", "relative/path",
                    "https://example.com/\n", 42, None):
            with self.subTest(url=url):
                self.assertIsNone(site_config.safe_url(url))
                with self.assertRaises(site_config.SiteConfigError):
                    site_config.parse({"home_link": {"label": "x", "url": url}})

    def test_flip_sound_url_only_accepts_same_site_paths(self):
        self.assertEqual(site_config.parse({"flip_sound_url": "/v2/assets/my-flip.mp3"}).flip_sound_url,
                         "/v2/assets/my-flip.mp3")
        self.assertIsNone(site_config.parse({"flip_sound_url": ""}).flip_sound_url)
        for url in ("https://example.com/flip.mp3", "//example.com/f.mp3", "javascript:x", "flip.mp3", 3):
            with self.subTest(url=url), self.assertRaises(site_config.SiteConfigError):
                site_config.parse({"flip_sound_url": url})

    def test_bad_shapes_rejected(self):
        for cfg in ({"site_name": ""}, {"site_name": 3}, {"site_name": "x" * 41}, {"site_name": "a\nb"},
                    {"home_link": "https://example.com/"}, {"home_link": {"url": "/"}},
                    {"home_link": {"label": "", "url": "/"}}, {"home_link": {"label": "x", "url": "/", "extra": 1}}):
            with self.subTest(cfg=cfg), self.assertRaises(site_config.SiteConfigError):
                site_config.parse(cfg)

    def test_bad_config_refuses_start(self):
        r = import_only({"passcode": PASS, "home_link": {"label": "x", "url": "javascript:alert(1)"}})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("home_link.url", r.stderr)
        self.assertIn("拒绝启动", r.stderr)
        r = import_only({"passcode": PASS, "timezone": "Nowhere/Nope"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("timezone", r.stderr)


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.live = LiveApp()
        self.addCleanup(self.live.close)

    def test_default_site_has_neutral_name_and_no_home_link(self):
        self.live.start({"passcode": PASS})
        status, _, page = self.live.req("GET", "/v2/")
        self.assertEqual(status, 200)
        self.assertIn(f"<title>{site_config.DEFAULT_SITE_NAME}</title>", page.decode())  # 未登录：登录页
        self.live.login(PASS)
        page = self.live.req("GET", "/v2/")[2].decode()
        self.assertIn(f"<title>{site_config.DEFAULT_SITE_NAME}</title>", page)
        self.assertNotIn("__SITE_NAME__", page)
        self.assertNotIn("home-link", page)
        status, got = self.live.json("GET", "/api/members")
        self.assertEqual(got["site"], {"name": site_config.DEFAULT_SITE_NAME, "home_link": None,
                                              "flip_sound_url": None})

    def test_configured_name_and_link_reach_every_page(self):
        name = "小书房<&>"
        self.live.start({"passcode": PASS, "site_name": name,
                         "home_link": {"label": "回首页", "url": "https://example.com/home/"}})
        login_page = self.live.req("GET", "/")[2].decode()
        self.assertIn("<title>小书房&lt;&amp;&gt;</title>", login_page)
        self.live.login(PASS)
        for path in ("/", "/v2/"):
            with self.subTest(path=path):
                page = self.live.req("GET", path)[2].decode()
                self.assertIn("小书房&lt;&amp;&gt;", page)
                self.assertNotIn(name, page, "站名必须转义后再进 HTML")
        status, got = self.live.json("GET", "/api/members")
        self.assertEqual(got["site"], {"name": name, "home_link": {"label": "回首页", "url": "https://example.com/home/"},
                                       "flip_sound_url": None})


if __name__ == "__main__":
    unittest.main()
