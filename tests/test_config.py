import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sabbath_mode import config

try:
    import tomllib  # noqa: F401
    HAVE_TOML = True
except ModuleNotFoundError:
    try:
        import tomli  # noqa: F401
        HAVE_TOML = True
    except ModuleNotFoundError:
        HAVE_TOML = False

ROOT = Path(__file__).parent.parent


class ConfigTests(unittest.TestCase):
    def _clean_env(self):
        return {k: v for k, v in os.environ.items() if not k.startswith("SABBATH_MODE_")}

    def test_ini_example_loads(self):
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cfg = config.load(ROOT / "config.example.ini")
        self.assertIsNone(cfg.havdalah_minutes)
        self.assertEqual(cfg.on_offset_minutes, 30)

    @unittest.skipUnless(HAVE_TOML, "needs tomllib/tomli")
    def test_toml_example_loads(self):
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cfg = config.load(ROOT / "config.example.toml")
        self.assertEqual(cfg.candle_minutes, 18)
        self.assertFalse(cfg.israel)

    @unittest.skipUnless(HAVE_TOML, "needs tomllib/tomli")
    def test_rabbeinu_tam_toml(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text('[location]\nzip = "10001"\nhavdalah_minutes = 72\n'
                         '[schedule]\non_offset_minutes = 60\noff_offset_minutes = 0\n')
            with mock.patch.dict(os.environ, self._clean_env(), clear=True):
                cfg = config.load(p)
        self.assertEqual((cfg.havdalah_minutes, cfg.on_offset_minutes, cfg.off_offset_minutes), (72, 60, 0))

    def test_env_overrides_file(self):
        env = self._clean_env()
        env["SABBATH_MODE_ON_OFFSET_MINUTES"] = "45"
        with mock.patch.dict(os.environ, env, clear=True):
            cfg = config.load(ROOT / "config.example.ini")
        self.assertEqual(cfg.on_offset_minutes, 45)

    def test_unknown_key_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.ini"
            p.write_text("[x]\non_ofset_minutes = 5\n")
            with self.assertRaises(config.ConfigError):
                config.load(p)


if __name__ == "__main__":
    unittest.main()
